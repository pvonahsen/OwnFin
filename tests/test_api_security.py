"""
Tests for main.py's API-level security hardening (issues #32, #40):
- No wildcard CORS header on API responses
- Optional API_AUTH_TOKEN auth (HTTP Basic or Bearer), off by default,
  covering EVERY route when enabled — not just /api/* — since the static
  frontend bundle must not be reachable unauthenticated either (a token
  baked into the bundle via a build-time var would otherwise be extractable
  by anyone who can download the bundle itself).
"""
import base64
import os

import pytest


# ── CORS ──────────────────────────────────────────────────────────────────────

def test_no_cors_header_by_default(client):
    r = client.get("/api/version", headers={"Origin": "https://evil.example.com"})
    assert r.status_code == 200
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}


def test_cross_origin_read_not_permitted(client):
    """Without an Access-Control-Allow-Origin header, a browser would refuse
    to expose this response to cross-origin JS — verify the header allowing
    that is absent on a data-bearing endpoint too, not just /api/version."""
    r = client.get("/api/positions?owner=Paul", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}


# ── Optional auth (off by default) ───────────────────────────────────────────

def _basic(username: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()


@pytest.fixture
def with_api_token():
    os.environ["API_AUTH_TOKEN"] = "test-token-123"
    yield "test-token-123"
    os.environ.pop("API_AUTH_TOKEN", None)


def test_auth_disabled_by_default(client):
    assert os.environ.get("API_AUTH_TOKEN") is None
    r = client.get("/api/positions?owner=Paul")
    assert r.status_code == 200


def test_rejects_missing_credentials_when_configured(client, with_api_token):
    r = client.get("/api/positions?owner=Paul")
    assert r.status_code == 401


def test_401_includes_www_authenticate_basic_challenge(client, with_api_token):
    """So browsers show a native login prompt instead of a silent failure."""
    r = client.get("/api/positions?owner=Paul")
    assert r.headers.get("www-authenticate", "").lower().startswith("basic")


# ── Bearer token (scripts / non-browser clients) ─────────────────────────────

def test_bearer_rejects_wrong_token(client, with_api_token):
    r = client.get("/api/positions?owner=Paul", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_bearer_accepts_correct_token(client, with_api_token):
    r = client.get("/api/positions?owner=Paul", headers={"Authorization": f"Bearer {with_api_token}"})
    assert r.status_code == 200


# ── Basic auth (browser-native) ──────────────────────────────────────────────

def test_basic_rejects_wrong_password(client, with_api_token):
    r = client.get("/api/positions?owner=Paul", headers={"Authorization": _basic("anyuser", "wrong")})
    assert r.status_code == 401


def test_basic_accepts_correct_password_any_username(client, with_api_token):
    """Only one shared secret exists — the username is not checked."""
    r = client.get("/api/positions?owner=Paul", headers={"Authorization": _basic("whoever", with_api_token)})
    assert r.status_code == 200


def test_basic_rejects_malformed_header(client, with_api_token):
    r = client.get("/api/positions?owner=Paul", headers={"Authorization": "Basic not-valid-base64!!"})
    assert r.status_code == 401


# ── Exempt paths ──────────────────────────────────────────────────────────────

def test_version_endpoint_exempt(client, with_api_token):
    r = client.get("/api/version")
    assert r.status_code == 200


def test_bank_sync_callback_exempt(client, with_api_token):
    """Must stay reachable unauthenticated — it's hit by the bank's own
    browser redirect, which can't attach any credentials."""
    r = client.get("/api/banking/sync/callback?code=x&state=nonexistent")
    # 400 (unknown state) proves auth didn't block it — a 401 would mean it did.
    assert r.status_code == 400


# ── Static assets / frontend bundle also guarded (issue #40) ────────────────

def test_root_path_requires_auth_when_configured(client, with_api_token):
    """The whole point of #40: the served SPA bundle must not be reachable
    unauthenticated either, or a token baked into it would be extractable."""
    r = client.get("/")
    assert r.status_code == 401


def test_root_path_open_by_default(client):
    r = client.get("/")
    assert r.status_code != 401


def test_root_path_accessible_with_correct_credentials(client, with_api_token):
    r = client.get("/", headers={"Authorization": f"Bearer {with_api_token}"})
    assert r.status_code != 401
