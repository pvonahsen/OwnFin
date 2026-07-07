"""
Tests for main.py's API-level security hardening (issue #32):
- No wildcard CORS header on API responses
- Optional API_AUTH_TOKEN bearer-token middleware, off by default
"""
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


# ── Optional bearer token ────────────────────────────────────────────────────

@pytest.fixture
def with_api_token():
    os.environ["API_AUTH_TOKEN"] = "test-token-123"
    yield "test-token-123"
    os.environ.pop("API_AUTH_TOKEN", None)


def test_auth_disabled_by_default(client):
    """No API_AUTH_TOKEN set — every existing test in this suite already
    proves this via the shared client fixture, but assert it explicitly."""
    assert os.environ.get("API_AUTH_TOKEN") is None
    r = client.get("/api/positions?owner=Paul")
    assert r.status_code == 200


def test_rejects_missing_token_when_configured(client, with_api_token):
    r = client.get("/api/positions?owner=Paul")
    assert r.status_code == 401


def test_rejects_wrong_token_when_configured(client, with_api_token):
    r = client.get("/api/positions?owner=Paul", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_accepts_correct_token(client, with_api_token):
    r = client.get("/api/positions?owner=Paul", headers={"Authorization": f"Bearer {with_api_token}"})
    assert r.status_code == 200


def test_version_endpoint_exempt_from_token(client, with_api_token):
    r = client.get("/api/version")
    assert r.status_code == 200


def test_bank_sync_callback_exempt_from_token(client, with_api_token):
    """Must stay reachable unauthenticated — it's hit by the bank's own
    browser redirect, which can't attach a bearer token."""
    r = client.get("/api/banking/sync/callback?code=x&state=nonexistent")
    # 400 (unknown state) proves auth didn't block it — a 401 would mean it did.
    assert r.status_code == 400


def test_non_api_paths_unaffected_by_token(client, with_api_token):
    r = client.get("/")
    assert r.status_code != 401
