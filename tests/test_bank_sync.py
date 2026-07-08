"""
Tests for automated bank sync (Phase 0): provider adapters, the shared
ingestion pipeline, the sync runner, and the /api/banking/sync/* router.

Everything provider-side is mocked — no live Enable Banking or FinTS
credentials are used or required.
"""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import database


# ── database.banking.ingest_bank_transaction_row ────────────────────────────

def _bank_account(db_conn, owner="Paul", name="Test Account"):
    return database.create_bank_account(db_conn, {
        "name": name, "account_type": "checking", "owner": owner,
        "bank": "Test", "iban": None, "currency": "EUR",
    })


def test_ingest_row_inserts_transaction(db_conn):
    acct_id = _bank_account(db_conn)
    row = {
        "date": "2026-06-01", "amount": -12.5, "description": "Coffee",
        "counterparty": "Cafe", "counterparty_iban": None, "booking_type": "CARD",
        "original_category": "Andere", "is_transfer": 0, "split_ratio": 1.0,
        "imported_hash": "hash1",
    }
    tx_id = database.ingest_bank_transaction_row(db_conn, [], acct_id, row)
    assert tx_id is not None
    db_conn.commit()

    txns = database.get_bank_transactions(db_conn, account_id=acct_id)
    assert len(txns) == 1
    assert txns[0]["amount"] == -12.5


def test_ingest_row_dedups_by_hash(db_conn):
    acct_id = _bank_account(db_conn)
    row = {
        "date": "2026-06-01", "amount": -5.0, "description": "Snack",
        "counterparty": "Kiosk", "counterparty_iban": None, "booking_type": "CARD",
        "original_category": "Andere", "is_transfer": 0, "split_ratio": 1.0,
        "imported_hash": "dup-hash",
    }
    first = database.ingest_bank_transaction_row(db_conn, [], acct_id, row)
    second = database.ingest_bank_transaction_row(db_conn, [], acct_id, row)
    assert first is not None
    assert second is None


def test_ingest_row_applies_cat_rules(db_conn):
    acct_id = _bank_account(db_conn)
    rules = [{"keyword": "netflix", "field": "description", "match_type": "contains",
              "category": "Streaming", "priority": 0}]
    row = {
        "date": "2026-06-01", "amount": -9.99, "description": "NETFLIX.COM",
        "counterparty": "Netflix", "counterparty_iban": None, "booking_type": "CARD",
        "original_category": "Andere", "is_transfer": 0, "split_ratio": 1.0,
        "imported_hash": "netflix-hash",
    }
    database.ingest_bank_transaction_row(db_conn, rules, acct_id, row)
    db_conn.commit()
    txns = database.get_bank_transactions(db_conn, account_id=acct_id)
    assert txns[0]["custom_category"] == "Streaming"


# ── bank_sync.enable_banking mapping ─────────────────────────────────────────

def _eb_transaction(amount=25.0, indicator="DBIT", name="Rewe", iban="AT001", note=None,
                     remittance=None, entry_ref="ref-1"):
    party = SimpleNamespace(
        name=name,
        organisation_id=SimpleNamespace(scheme_name="IBAN", identification=iban) if iban else None,
        private_id=None,
    )
    return SimpleNamespace(
        transaction_amount=SimpleNamespace(amount=amount, currency="EUR"),
        credit_debit_indicator=indicator,
        status="BOOK",
        entry_reference=entry_ref,
        creditor=party if indicator == "DBIT" else None,
        debtor=party if indicator == "CRDT" else None,
        booking_date="2026-06-01",
        value_date=None,
        transaction_date=None,
        remittance_information=remittance,
        note=note,
    )


def test_enable_banking_maps_debit_as_negative():
    from bank_sync.enable_banking import EnableBankingClient
    t = _eb_transaction(amount=25.0, indicator="DBIT", remittance=["Groceries"])
    row = EnableBankingClient._map_transaction(t, own_ibans=set())
    assert row["amount"] == -25.0
    assert row["counterparty"] == "Rewe"
    assert row["counterparty_iban"] == "AT001"
    assert row["description"] == "Groceries"
    assert row["date"] == "2026-06-01"


def test_enable_banking_maps_credit_as_positive():
    from bank_sync.enable_banking import EnableBankingClient
    t = _eb_transaction(amount=1000.0, indicator="CRDT", name="Employer", iban="AT999")
    row = EnableBankingClient._map_transaction(t, own_ibans=set())
    assert row["amount"] == 1000.0
    assert row["counterparty"] == "Employer"


def test_enable_banking_marks_own_iban_as_transfer():
    from bank_sync.enable_banking import EnableBankingClient
    t = _eb_transaction(iban="AT001")
    row = EnableBankingClient._map_transaction(t, own_ibans={"AT001"})
    assert row["is_transfer"] == 1


def test_enable_banking_dedup_hash_stable_for_same_entry_reference():
    from bank_sync.enable_banking import EnableBankingClient
    t1 = _eb_transaction(entry_ref="same-ref")
    t2 = _eb_transaction(entry_ref="same-ref")
    row1 = EnableBankingClient._map_transaction(t1, own_ibans=set())
    row2 = EnableBankingClient._map_transaction(t2, own_ibans=set())
    assert row1["imported_hash"] == row2["imported_hash"]


# ── bank_sync.fints_client mapping ───────────────────────────────────────────

class _FakeAmount:
    def __init__(self, amount, currency="EUR"):
        self.amount = amount
        self.currency = currency


class _FakeMt940Tx:
    def __init__(self, data):
        self.data = data


def test_fints_maps_signed_amount_from_mt940():
    from bank_sync.fints_client import FinTSClient
    t = _FakeMt940Tx({
        "amount": _FakeAmount(-42.5), "date": "2026-06-02",
        "purpose": "Rent", "applicant_name": "Landlord",
        "gvc_applicant_iban": "DE001", "customer_reference": "ref-xyz",
    })
    row = FinTSClient._map_transaction(t, own_ibans=set())
    assert row["amount"] == -42.5
    assert row["description"] == "Rent"
    assert row["counterparty"] == "Landlord"
    assert row["counterparty_iban"] == "DE001"


def test_fints_falls_back_to_synthesized_hash_without_reference():
    from bank_sync.fints_client import FinTSClient
    t = _FakeMt940Tx({"amount": _FakeAmount(-10.0), "date": "2026-06-03", "purpose": "X"})
    row = FinTSClient._map_transaction(t, own_ibans=set())
    assert row["imported_hash"]  # non-empty, deterministic


# ── bank_sync.sync_runner ────────────────────────────────────────────────────

def _make_connection(db_conn, provider="enablebanking", owner="Paul", **extra):
    acct_id = _bank_account(db_conn, owner=owner)
    data = {
        "owner": owner, "provider": provider,
        "institution_id": "TestBank", "account_id_external": "ext-1",
        "account_id": acct_id, **extra,
    }
    conn_id = database.create_bank_sync_connection(db_conn, data)
    db_conn.commit()
    return database.get_bank_sync_connection(db_conn, conn_id)


def test_run_connection_sync_ingests_rows(db_conn):
    connection = _make_connection(db_conn)
    fake_rows = [{
        "date": "2026-06-01", "amount": -5.0, "description": "Test",
        "counterparty": "X", "counterparty_iban": None, "booking_type": "CARD",
        "original_category": "Andere", "is_transfer": 0, "split_ratio": 1.0,
        "imported_hash": "sync-hash-1",
    }]
    with patch("bank_sync.sync_runner.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.fetch_transactions.return_value = fake_rows
        from bank_sync.sync_runner import run_connection_sync
        result = run_connection_sync(db_conn, connection)

    assert result == {"imported": 1, "skipped": 0}
    updated = database.get_bank_sync_connection(db_conn, connection["id"])
    assert updated["status"] == "active"
    assert updated["last_synced_at"] is not None


def test_run_connection_sync_dedups_across_runs(db_conn):
    connection = _make_connection(db_conn)
    fake_rows = [{
        "date": "2026-06-01", "amount": -5.0, "description": "Test",
        "counterparty": "X", "counterparty_iban": None, "booking_type": "CARD",
        "original_category": "Andere", "is_transfer": 0, "split_ratio": 1.0,
        "imported_hash": "sync-hash-dup",
    }]
    with patch("bank_sync.sync_runner.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.fetch_transactions.return_value = fake_rows
        from bank_sync.sync_runner import run_connection_sync
        run_connection_sync(db_conn, connection)
        connection = database.get_bank_sync_connection(db_conn, connection["id"])
        second = run_connection_sync(db_conn, connection)

    assert second == {"imported": 0, "skipped": 1}


def test_run_connection_sync_raises_when_not_configured(db_conn):
    connection = _make_connection(db_conn)
    with patch("bank_sync.sync_runner.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = False
        from bank_sync.sync_runner import run_connection_sync
        with pytest.raises(RuntimeError):
            run_connection_sync(db_conn, connection)


def test_run_all_active_connections_isolates_failures(db_conn):
    good = _make_connection(db_conn, owner="Paul", account_id_external="ext-good")
    bad = _make_connection(db_conn, owner="Lena", account_id_external="ext-bad")

    def fake_fetch(account_uid, *a, **kw):
        if account_uid == "ext-bad":
            raise RuntimeError("provider error")
        return [{
            "date": "2026-06-01", "amount": -1.0, "description": "ok",
            "counterparty": None, "counterparty_iban": None, "booking_type": None,
            "original_category": "Andere", "is_transfer": 0, "split_ratio": 1.0,
            "imported_hash": "isolation-hash",
        }]

    with patch("bank_sync.sync_runner.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.fetch_transactions.side_effect = fake_fetch
        from bank_sync.sync_runner import run_all_active_connections
        result = run_all_active_connections(db_conn)

    assert result["imported"] == 1
    assert result["errors"] == 1
    good_updated = database.get_bank_sync_connection(db_conn, good["id"])
    bad_updated = database.get_bank_sync_connection(db_conn, bad["id"])
    assert good_updated["status"] == "active"
    assert bad_updated["status"] == "error"
    assert bad_updated["last_error"]


def test_run_all_active_connections_skips_inactive(db_conn):
    connection = _make_connection(db_conn, status="error")
    with patch("bank_sync.sync_runner.EnableBankingClient") as MockClient:
        from bank_sync.sync_runner import run_all_active_connections
        result = run_all_active_connections(db_conn)
    assert result == {"imported": 0, "skipped": 0, "errors": 0}
    MockClient.assert_not_called()


# ── Pending auth (PSD2 state correlation) ────────────────────────────────────

def test_pending_auth_round_trip(db_conn):
    database.create_pending_auth(db_conn, "state-1", "Paul", "TestBank")
    popped = database.pop_pending_auth(db_conn, "state-1")
    assert popped["owner"] == "Paul"
    assert popped["institution_name"] == "TestBank"

    # one-time use — second pop returns None
    assert database.pop_pending_auth(db_conn, "state-1") is None


def test_pending_auth_unknown_state_returns_none(db_conn):
    assert database.pop_pending_auth(db_conn, "never-existed") is None


# ── /api/banking/sync router ─────────────────────────────────────────────────

def test_status_reports_unconfigured_by_default(client):
    r = client.get("/api/banking/sync/status")
    assert r.status_code == 200
    body = r.json()
    assert body["enablebanking_configured"] is False
    assert body["fints_configured"] is False


def test_institutions_400_when_unconfigured(client):
    r = client.get("/api/banking/sync/institutions?country=DE")
    assert r.status_code == 400


def test_connect_400_when_unconfigured(client):
    r = client.post("/api/banking/sync/connect", json={
        "owner": "Paul", "institution_name": "TestBank", "country": "DE",
    })
    assert r.status_code == 400


def test_connect_fints_400_when_unconfigured(client):
    r = client.post("/api/banking/sync/connect-fints", json={
        "owner": "Paul", "blz": "12345678", "login": "user",
        "account_iban": "DE001", "endpoint": "https://example.com/fints",
    })
    assert r.status_code == 400


def test_connect_fints_creates_connection_and_account(client):
    with patch("routers.bank_sync.FinTSClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        r = client.post("/api/banking/sync/connect-fints", json={
            "owner": "Paul", "blz": "12345678", "login": "user",
            "account_iban": "DE001", "endpoint": "https://example.com/fints",
        })
    assert r.status_code == 200
    connection_id = r.json()["connection_id"]

    conns = client.get("/api/banking/sync/connections?owner=Paul").json()
    assert any(c["id"] == connection_id for c in conns)
    accounts = client.get("/api/banking/accounts?owner=Paul").json()
    assert any(a["bank"] == "FinTS" for a in accounts)


def test_connections_scoped_by_owner(client):
    with patch("routers.bank_sync.FinTSClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        client.post("/api/banking/sync/connect-fints", json={
            "owner": "Paul", "blz": "1", "login": "u", "account_iban": "DE1", "endpoint": "e",
        })
        client.post("/api/banking/sync/connect-fints", json={
            "owner": "Lena", "blz": "2", "login": "u2", "account_iban": "DE2", "endpoint": "e2",
        })

    paul_conns = client.get("/api/banking/sync/connections?owner=Paul").json()
    lena_conns = client.get("/api/banking/sync/connections?owner=Lena").json()
    assert all(c["owner"] == "Paul" for c in paul_conns)
    assert all(c["owner"] == "Lena" for c in lena_conns)
    assert len(paul_conns) == 1
    assert len(lena_conns) == 1


def test_delete_connection(client):
    with patch("routers.bank_sync.FinTSClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        r = client.post("/api/banking/sync/connect-fints", json={
            "owner": "Paul", "blz": "1", "login": "u", "account_iban": "DE1", "endpoint": "e",
        })
    connection_id = r.json()["connection_id"]

    r2 = client.delete(f"/api/banking/sync/{connection_id}")
    assert r2.status_code == 200
    conns = client.get("/api/banking/sync/connections?owner=Paul").json()
    assert not any(c["id"] == connection_id for c in conns)


def test_delete_nonexistent_connection_404(client):
    r = client.delete("/api/banking/sync/999999")
    assert r.status_code == 404


def _connect_enablebanking(client, db_conn, owner="Paul", session_id="sess-1", state="state-eb"):
    database.create_pending_auth(db_conn, state, owner, "TestBank")
    with patch("routers.bank_sync.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.complete_authorization.return_value = {
            "session_id": session_id,
            "accounts": [{"uid": "acc-uid-1", "iban": "AT12345", "name": "Girokonto", "currency": "EUR"}],
            "consent_expires_at": "2026-09-01T00:00:00Z",
        }
        client.get(f"/api/banking/sync/callback?code=abc&state={state}", follow_redirects=False)
    conns = client.get(f"/api/banking/sync/connections?owner={owner}").json()
    return conns[0]["id"]


def test_delete_enablebanking_connection_revokes_remote_session(client, db_conn):
    connection_id = _connect_enablebanking(client, db_conn)

    with patch("routers.bank_sync.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.close_session.return_value = None
        r = client.delete(f"/api/banking/sync/{connection_id}")

    assert r.status_code == 200
    assert r.json()["remote_session_revoked"] is True
    MockClient.return_value.close_session.assert_called_once_with("sess-1")
    conns = client.get("/api/banking/sync/connections?owner=Paul").json()
    assert not any(c["id"] == connection_id for c in conns)


def test_delete_enablebanking_connection_tolerates_revoke_failure(client, db_conn):
    """A failed remote revoke must not block local deletion — the connection
    is still removed, the failure is only surfaced in the response flag."""
    connection_id = _connect_enablebanking(client, db_conn)

    with patch("routers.bank_sync.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.close_session.side_effect = RuntimeError("upstream 500")
        r = client.delete(f"/api/banking/sync/{connection_id}")

    assert r.status_code == 200
    assert r.json()["remote_session_revoked"] is False
    conns = client.get("/api/banking/sync/connections?owner=Paul").json()
    assert not any(c["id"] == connection_id for c in conns)


def _connect_enablebanking_multi_account(client, db_conn, owner="Paul", session_id="sess-shared", state="state-multi"):
    """One PSD2 consent covering two accounts — the callback creates one
    connection row per account, all sharing the same session_id."""
    database.create_pending_auth(db_conn, state, owner, "TestBank")
    with patch("routers.bank_sync.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.complete_authorization.return_value = {
            "session_id": session_id,
            "accounts": [
                {"uid": "acc-uid-a", "iban": "AT111", "name": "Girokonto", "currency": "EUR"},
                {"uid": "acc-uid-b", "iban": "AT222", "name": "Sparkonto", "currency": "EUR"},
            ],
            "consent_expires_at": "2026-09-01T00:00:00Z",
        }
        client.get(f"/api/banking/sync/callback?code=abc&state={state}", follow_redirects=False)
    conns = client.get(f"/api/banking/sync/connections?owner={owner}").json()
    return [c["id"] for c in conns]


def test_delete_shared_session_connection_defers_revocation(client, db_conn):
    """Deleting one of two connections that share an Enable Banking session
    must NOT revoke it — the sibling still needs that access."""
    id_a, id_b = _connect_enablebanking_multi_account(client, db_conn)

    with patch("routers.bank_sync.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        r = client.delete(f"/api/banking/sync/{id_a}")

    assert r.status_code == 200
    assert r.json()["remote_session_revoked"] == "deferred"
    MockClient.return_value.close_session.assert_not_called()

    conns = client.get("/api/banking/sync/connections?owner=Paul").json()
    assert not any(c["id"] == id_a for c in conns)
    assert any(c["id"] == id_b for c in conns)


def test_delete_last_of_shared_session_revokes(client, db_conn):
    """Once only one connection on a shared session remains, deleting it
    should actually revoke the session — same as a never-shared connection."""
    id_a, id_b = _connect_enablebanking_multi_account(client, db_conn)

    with patch("routers.bank_sync.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        r1 = client.delete(f"/api/banking/sync/{id_a}")
        assert r1.json()["remote_session_revoked"] == "deferred"

        r2 = client.delete(f"/api/banking/sync/{id_b}")
        assert r2.json()["remote_session_revoked"] is True
        MockClient.return_value.close_session.assert_called_once_with("sess-shared")

    conns = client.get("/api/banking/sync/connections?owner=Paul").json()
    assert conns == []


def test_delete_fints_connection_does_not_attempt_revoke(client):
    with patch("routers.bank_sync.FinTSClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        r = client.post("/api/banking/sync/connect-fints", json={
            "owner": "Paul", "blz": "1", "login": "u", "account_iban": "DE1", "endpoint": "e",
        })
    connection_id = r.json()["connection_id"]

    with patch("routers.bank_sync.EnableBankingClient") as MockEB:
        r2 = client.delete(f"/api/banking/sync/{connection_id}")

    assert r2.status_code == 200
    assert r2.json()["remote_session_revoked"] is None
    MockEB.return_value.close_session.assert_not_called()


def test_run_sync_nonexistent_connection_404(client):
    r = client.post("/api/banking/sync/999999/run", json={})
    assert r.status_code == 404


def test_run_sync_ingests_transactions_via_background_task(client):
    with patch("routers.bank_sync.FinTSClient") as MockConfigClient:
        MockConfigClient.return_value.is_configured.return_value = True
        r = client.post("/api/banking/sync/connect-fints", json={
            "owner": "Paul", "blz": "1", "login": "u", "account_iban": "DE1", "endpoint": "e",
        })
    connection_id = r.json()["connection_id"]

    fake_rows = [{
        "date": "2026-06-01", "amount": -3.0, "description": "T",
        "counterparty": None, "counterparty_iban": None, "booking_type": None,
        "original_category": "Andere", "is_transfer": 0, "split_ratio": 1.0,
        "imported_hash": "router-run-hash",
    }]
    with patch("bank_sync.sync_runner.FinTSClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.fetch_transactions.return_value = fake_rows
        r2 = client.post(f"/api/banking/sync/{connection_id}/run", json={})
        assert r2.status_code == 200

    conns = client.get("/api/banking/sync/connections?owner=Paul").json()
    updated = next(c for c in conns if c["id"] == connection_id)
    assert updated["last_synced_at"] is not None


def test_connect_creates_pending_auth_and_returns_url(client, db_conn):
    with patch("routers.bank_sync.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.start_authorization.return_value = {
            "url": "https://bank.example.com/auth", "authorization_id": "auth-1", "state": "state-abc",
        }
        r = client.post("/api/banking/sync/connect", json={
            "owner": "Paul", "institution_name": "TestBank", "country": "DE",
        })
    assert r.status_code == 200
    assert r.json()["url"] == "https://bank.example.com/auth"

    pending = db_conn.execute(
        "SELECT * FROM bank_sync_pending_auth WHERE state=?", ("state-abc",)
    ).fetchone()
    assert pending is not None
    assert pending["owner"] == "Paul"
    assert pending["institution_name"] == "TestBank"


def test_callback_completes_flow_and_creates_connection(client, db_conn):
    database.create_pending_auth(db_conn, "state-xyz", "Paul", "TestBank")

    with patch("routers.bank_sync.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.complete_authorization.return_value = {
            "session_id": "sess-1",
            "accounts": [{"uid": "acc-uid-1", "iban": "AT12345", "name": "Girokonto", "currency": "EUR"}],
            "consent_expires_at": "2026-09-01T00:00:00Z",
        }
        r = client.get(
            "/api/banking/sync/callback?code=abc&state=state-xyz", follow_redirects=False,
        )
    assert r.status_code in (302, 307)
    assert "bank_sync=success" in r.headers["location"]

    conns = client.get("/api/banking/sync/connections?owner=Paul").json()
    assert any(c["account_id_external"] == "acc-uid-1" for c in conns)


def test_callback_unknown_state_400(client):
    r = client.get("/api/banking/sync/callback?code=abc&state=never-existed")
    assert r.status_code == 400


def test_callback_consumes_pending_auth_once(client, db_conn):
    database.create_pending_auth(db_conn, "state-once", "Paul", "TestBank")
    with patch("routers.bank_sync.EnableBankingClient") as MockClient:
        MockClient.return_value.is_configured.return_value = True
        MockClient.return_value.complete_authorization.return_value = {
            "session_id": "sess-2", "accounts": [], "consent_expires_at": None,
        }
        r1 = client.get("/api/banking/sync/callback?code=abc&state=state-once", follow_redirects=False)
        assert r1.status_code in (302, 307)
        r2 = client.get("/api/banking/sync/callback?code=abc&state=state-once", follow_redirects=False)
        assert r2.status_code == 400
