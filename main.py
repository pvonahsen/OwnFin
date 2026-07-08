import base64
import binascii
import hmac
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import database
import scheduler
from routers import (
    settings as settings_router,
    positions as positions_router,
    prices as prices_router,
    checkins as checkins_router,
    sparplans as sparplans_router,
    dividends as dividends_router,
    portfolio as portfolio_router,
    imports as imports_router,
    baselines as baselines_router,
    transactions as transactions_router,
    banking as banking_router,
    bank_sync as bank_sync_router,
    realized_gains as realized_gains_router,
    auth as auth_router,
    users as users_router,
    phases as phases_router,
)

_config_path = Path(__file__).parent / "config.json"
APP_VERSION = json.loads(_config_path.read_text())["version"]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def _log_db_stats() -> None:
    import sqlite3
    path = database.DB_PATH
    size = os.path.getsize(path) if os.path.exists(path) else 0
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    pos   = conn.execute("SELECT COUNT(*) FROM positions WHERE is_active=1").fetchone()[0]
    tx    = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    sells = conn.execute("SELECT COUNT(*) FROM transactions WHERE units < 0").fetchone()[0]
    deact = conn.execute("SELECT COUNT(*) FROM positions WHERE is_active=0").fetchone()[0]
    sell_names = conn.execute(
        "SELECT DISTINCT p.name FROM transactions t JOIN positions p ON t.position_id=p.id WHERE t.units < 0"
    ).fetchall()
    conn.close()
    logger.info(f"DB: {path} ({size:,} bytes)")
    logger.info(f"DB stats: {pos} aktive Positionen, {deact} inaktiv, {tx} Transaktionen, {sells} Verkäufe")
    if sell_names:
        logger.info(f"Positionen mit Verkäufen: {', '.join(r['name'] for r in sell_names)}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Finanz-Dashboard startet...")
    database.init_db()
    _log_db_stats()
    scheduler.start_scheduler()
    yield
    scheduler.stop_scheduler()
    logger.info("Finanz-Dashboard gestoppt")


app = FastAPI(
    title="Finanz-Dashboard",
    description="Persönliches Finanz-Dashboard mit Phasenmodell und Live-Kursen",
    version=APP_VERSION,
    lifespan=lifespan,
)

# No CORS middleware by default: the frontend is served same-origin by this
# same app in production, and the Vite dev server proxies /api server-side
# (see frontend/vite.config.js), so no cross-origin browser access is
# legitimately needed. A wildcard here previously let any website's JS
# fetch() this API from the LAN and read the response — see issue #32.
# If a genuinely different frontend origin is required, set CORS_ALLOWED_ORIGIN
# to that *exact* origin — never a wildcard.
_cors_origin = os.environ.get("CORS_ALLOWED_ORIGIN")
if _cors_origin:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[_cors_origin],
        allow_methods=["*"],
        allow_headers=["*"],
    )

# Optional shared-secret auth, off by default (matches pre-existing behavior —
# this app has no real session/login system, HA add-on installs rely on HA
# Ingress for access control). Set API_AUTH_TOKEN to require credentials on
# EVERY request — not just /api/*, but the served frontend bundle and static
# assets too. That's deliberate: the frontend has no server-side session, so
# if only /api/* were guarded, the token would have to be baked into the
# built JS bundle (via a build-time env var) for the app to call its own API
# — and since the bundle itself would be unauthenticated, anyone who can
# reach the server could download it and extract the token. Guarding
# everything sidesteps that: browsers handle a Basic-Auth challenge natively
# (native login prompt, credentials cached and re-attached automatically to
# every same-origin request including the bundle) with no token ever baked
# into frontend code. `Authorization: Bearer <token>` is also accepted, for
# scripts/non-browser API clients. The bank redirect callback must stay
# reachable unauthenticated either way. Read the token fresh on every
# request (not cached at import time) so it's testable via monkeypatch/env
# changes without needing to reload this module.
_AUTH_EXEMPT_PATHS = {"/api/version", "/api/banking/sync/callback"}


def _matches_token(candidate: str, token: str) -> bool:
    return hmac.compare_digest(candidate.encode(), token.encode())


def _is_authorized(auth_header: str, token: str) -> bool:
    if auth_header.startswith("Bearer "):
        return _matches_token(auth_header[len("Bearer "):], token)
    if auth_header.startswith("Basic "):
        try:
            decoded = base64.b64decode(auth_header[len("Basic "):]).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            return False
        _, _, password = decoded.partition(":")
        return _matches_token(password, token)
    return False


@app.middleware("http")
async def api_auth_middleware(request: Request, call_next):
    token = os.environ.get("API_AUTH_TOKEN")
    if token and request.url.path not in _AUTH_EXEMPT_PATHS:
        if not _is_authorized(request.headers.get("Authorization", ""), token):
            return JSONResponse(
                {"detail": "Unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="OwnFin"'},
            )
    return await call_next(request)


# Alle Router einbinden
app.include_router(settings_router.router)
app.include_router(positions_router.router)
app.include_router(prices_router.router)
app.include_router(checkins_router.router)
app.include_router(sparplans_router.router)
app.include_router(dividends_router.router)
app.include_router(portfolio_router.router)
app.include_router(imports_router.router)
app.include_router(baselines_router.router)
app.include_router(transactions_router.router)
app.include_router(banking_router.router)
app.include_router(bank_sync_router.router)
app.include_router(realized_gains_router.router)
app.include_router(auth_router.router)
app.include_router(users_router.router)
app.include_router(phases_router.router)


@app.get("/api/version")
def get_version():
    return {"version": APP_VERSION}


_dist = os.path.join(os.path.dirname(__file__), "frontend", "dist")
if os.path.isdir(_dist):
    app.mount("/assets", StaticFiles(directory=os.path.join(_dist, "assets")), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        candidate = os.path.join(_dist, full_path)
        if full_path and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(os.path.join(_dist, "index.html"))
else:
    # Dev fallback: serve raw index.html (no Vite build present)
    @app.get("/", include_in_schema=False)
    def serve_frontend_dev():
        return FileResponse(os.path.join(os.path.dirname(__file__), "frontend", "index.html"))
