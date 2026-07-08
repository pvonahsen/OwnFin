import logging
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
import sqlite3

import database
from bank_sync import EnableBankingClient, FinTSClient, run_connection_sync

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/banking/sync", tags=["bank_sync"])


class ConnectRequest(BaseModel):
    owner: str
    institution_name: str
    country: str = "DE"


class FinTSConnectRequest(BaseModel):
    owner: str
    blz: str
    login: str
    account_iban: str
    endpoint: str


class RunSyncRequest(BaseModel):
    pin: Optional[str] = None


@router.get("/status")
def sync_status():
    """Whether each provider has credentials configured — drives the UI's
    'connect automatically' availability."""
    return {
        "enablebanking_configured": EnableBankingClient().is_configured(),
        "fints_configured": FinTSClient().is_configured(),
    }


@router.get("/institutions")
def list_institutions(country: str = Query("DE")):
    client = EnableBankingClient()
    if not client.is_configured():
        raise HTTPException(400, "Enable Banking ist nicht konfiguriert (ENABLEBANKING_APP_ID / Private Key fehlt)")
    try:
        return client.list_institutions(country)
    except Exception as e:
        raise HTTPException(502, f"Enable Banking Anfrage fehlgeschlagen: {e}")


@router.post("/connect")
def start_connect(body: ConnectRequest, db: sqlite3.Connection = Depends(database.get_db)):
    """Begin the PSD2 consent flow. Frontend should navigate the browser to
    the returned url; the bank sends the user back to
    ENABLEBANKING_REDIRECT_URL with `code` and `state` query params — nothing
    else, so the owner/institution are persisted server-side keyed by `state`
    (bank_sync_pending_auth) rather than round-tripped through the redirect."""
    client = EnableBankingClient()
    if not client.is_configured():
        raise HTTPException(400, "Enable Banking ist nicht konfiguriert (ENABLEBANKING_APP_ID / Private Key fehlt)")
    try:
        result = client.start_authorization(body.institution_name, body.country)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(502, f"Enable Banking Anfrage fehlgeschlagen: {e}")

    database.create_pending_auth(db, result["state"], body.owner, body.institution_name)
    return {"url": result["url"]}


@router.get("/callback")
def complete_connect(
    code: str = Query(...),
    state: str = Query(...),
    db: sqlite3.Connection = Depends(database.get_db),
):
    """The bank redirects the browser here directly after consent. Completes
    the flow and redirects on to the app UI rather than returning raw JSON,
    since this is a real page navigation, not an API call from the frontend."""
    pending = database.pop_pending_auth(db, state)
    if not pending:
        raise HTTPException(400, "Unbekannter oder abgelaufener Autorisierungs-State")
    owner, institution_name = pending["owner"], pending["institution_name"]

    client = EnableBankingClient()
    if not client.is_configured():
        raise HTTPException(400, "Enable Banking ist nicht konfiguriert")
    try:
        result = client.complete_authorization(code)
    except Exception as e:
        logger.error(f"Enable Banking Autorisierung fehlgeschlagen für {owner}/{institution_name}: {e}")
        return RedirectResponse(url="/?bank_sync=error")

    for acc in result["accounts"]:
        acct_name = f"{institution_name} {acc['name'] or acc['uid'][:8]}"
        existing = db.execute(
            "SELECT id FROM bank_accounts WHERE name=? AND owner=?", (acct_name, owner)
        ).fetchone()
        account_id = existing["id"] if existing else database.create_bank_account(db, {
            "name": acct_name,
            "account_type": "checking",
            "owner": owner,
            "bank": institution_name,
            "iban": acc.get("iban"),
            "currency": acc.get("currency", "EUR"),
        })
        database.create_bank_sync_connection(db, {
            "owner": owner,
            "provider": "enablebanking",
            "institution_id": institution_name,
            "account_id_external": acc["uid"],
            "account_id": account_id,
            "session_id": result["session_id"],
            "consent_expires_at": result["consent_expires_at"],
        })
    return RedirectResponse(url="/?bank_sync=success")


@router.post("/connect-fints")
def connect_fints(body: FinTSConnectRequest, db: sqlite3.Connection = Depends(database.get_db)):
    """Register a FinTS connection. No PIN is accepted here — it's only ever
    provided transiently per manual sync (POST /{id}/run) or via a
    FINTS_PIN_<id> environment variable for unattended scheduled sync."""
    client = FinTSClient()
    if not client.is_configured():
        raise HTTPException(400, "FinTS ist nicht konfiguriert (FINTS_PRODUCT_ID fehlt)")

    acct_name = f"FinTS {body.blz}"
    existing = db.execute(
        "SELECT id FROM bank_accounts WHERE name=? AND owner=?", (acct_name, body.owner)
    ).fetchone()
    account_id = existing["id"] if existing else database.create_bank_account(db, {
        "name": acct_name,
        "account_type": "checking",
        "owner": body.owner,
        "bank": "FinTS",
        "iban": body.account_iban,
        "currency": "EUR",
    })
    connection_id = database.create_bank_sync_connection(db, {
        "owner": body.owner,
        "provider": "fints",
        "institution_id": body.blz,
        "account_id_external": body.account_iban,
        "account_id": account_id,
        "fints_login": body.login,
        "fints_endpoint": body.endpoint,
    })
    return {"ok": True, "connection_id": connection_id}


@router.get("/connections")
def list_connections(owner: str = Query(...), db: sqlite3.Connection = Depends(database.get_db)):
    return database.get_bank_sync_connections(db, owner=owner)


@router.post("/{connection_id}/run")
def run_sync(
    connection_id: int,
    background_tasks: BackgroundTasks,
    body: RunSyncRequest = RunSyncRequest(),
    db: sqlite3.Connection = Depends(database.get_db),
):
    connection = database.get_bank_sync_connection(db, connection_id)
    if not connection:
        raise HTTPException(404, "Connection nicht gefunden")

    def _run():
        conn = database.get_conn()
        try:
            run_connection_sync(conn, connection, pin=body.pin)
            logger.info(f"Manueller Bank-Sync abgeschlossen für Connection {connection_id}")
        except Exception as e:
            database.update_bank_sync_connection(conn, connection_id, {"status": "error", "last_error": str(e)})
            logger.error(f"Manueller Bank-Sync fehlgeschlagen für Connection {connection_id}: {e}")
        finally:
            conn.close()

    background_tasks.add_task(_run)
    return {"ok": True, "message": "Sync gestartet (läuft im Hintergrund)"}


@router.delete("/{connection_id}")
def remove_connection(connection_id: int, db: sqlite3.Connection = Depends(database.get_db)):
    connection = database.get_bank_sync_connection(db, connection_id)
    if not connection:
        raise HTTPException(404, "Connection nicht gefunden")

    revoked = None
    if connection["provider"] == "enablebanking" and connection.get("session_id"):
        sibling_count = db.execute(
            "SELECT COUNT(*) FROM bank_sync_connections WHERE session_id=? AND id!=?",
            (connection["session_id"], connection_id),
        ).fetchone()[0]
        if sibling_count > 0:
            # One PSD2 consent can cover multiple accounts, each getting its
            # own connection row but sharing session_id. Revoking here would
            # kill the sibling connections' access too — defer until the last
            # connection on this session is removed.
            revoked = "deferred"
            logger.info(
                f"Connection {connection_id} shares its Enable Banking session with "
                f"{sibling_count} other connection(s) — skipping remote revocation"
            )
        else:
            client = EnableBankingClient()
            if client.is_configured():
                try:
                    client.close_session(connection["session_id"])
                    revoked = True
                except Exception as e:
                    revoked = False
                    logger.warning(
                        f"Could not revoke Enable Banking session for connection {connection_id}"
                        f" (removing locally anyway): {e}"
                    )

    database.delete_bank_sync_connection(db, connection_id)
    return {"ok": True, "remote_session_revoked": revoked}
