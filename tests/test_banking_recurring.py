"""
Tests for recurring/regular-expense detection (Phase 1: suggest-and-confirm).

Key invariants:
- Detection is deterministic (no ML) — same input always produces the same output
- A clean, regular charge (e.g. subscription) gets flagged with high confidence
- A one-off large purchase must NOT be flagged
- An irregular-interval charge must NOT be flagged
- Detection never auto-confirms — new candidates always land as 'suggested'
- Re-running detection never changes an already confirmed/dismissed series' status
- Confirm/dismiss/edit round-trip via the API
- Owner scoping: individual vs Gemeinsam series are disjoint
"""
import pytest

from recurring import detect_recurring_series


# ── Pure detection algorithm ─────────────────────────────────────────────────

def _tx(id_, date, amount, counterparty="Netflix", iban="IE001", desc=None, category="Andere"):
    return {
        "id": id_, "date": date, "amount": amount,
        "counterparty": counterparty, "counterparty_iban": iban,
        "description": desc or counterparty, "custom_category": None,
        "original_category": category, "is_transfer": 0,
    }


def test_detects_clean_monthly_charge():
    txs = [_tx(i + 1, d, -9.99) for i, d in enumerate(
        ["2026-01-05", "2026-02-05", "2026-03-06", "2026-04-04", "2026-05-05", "2026-06-06"]
    )]
    results = detect_recurring_series(txs)
    assert len(results) == 1
    assert results[0]["label"] == "Netflix"
    assert results[0]["interval_days"] == 30
    assert results[0]["confidence"] > 0.8
    assert results[0]["occurrence_count"] == 6


def test_does_not_flag_one_off_purchase():
    txs = [_tx(1, "2026-03-01", -1200.0, counterparty="Media Markt", iban="AT003")]
    assert detect_recurring_series(txs) == []


def test_does_not_flag_irregular_interval():
    txs = [_tx(i + 1, d, -20.0, counterparty="RandomShop", iban="AT004")
           for i, d in enumerate(["2026-01-02", "2026-01-25", "2026-04-10"])]
    assert detect_recurring_series(txs) == []


def test_ignores_transfers():
    txs = [{**_tx(i + 1, d, -100.0, counterparty="Savings", iban="AT005"), "is_transfer": 1}
           for i, d in enumerate(["2026-01-01", "2026-02-01", "2026-03-01"])]
    assert detect_recurring_series(txs) == []


def test_credit_and_debit_never_mixed():
    """A counterparty that both pays us and gets paid by us (e.g. a refund
    scenario) must not be clustered together — different signed directions."""
    txs = [_tx(i + 1, d, -50.0, counterparty="X", iban="AT006") for i, d in
           enumerate(["2026-01-01", "2026-02-01", "2026-03-01"])]
    txs += [_tx(i + 10, d, 50.0, counterparty="X", iban="AT006") for i, d in
            enumerate(["2026-01-15", "2026-02-15", "2026-03-15"])]
    results = detect_recurring_series(txs)
    # Two separate series (debit cluster + credit cluster), not one mixed cluster
    assert len(results) == 2
    signs = {r["expected_amount"] > 0 for r in results}
    assert signs == {True, False}


def test_deterministic_output():
    txs = [_tx(i + 1, d, -9.99) for i, d in enumerate(
        ["2026-01-05", "2026-02-05", "2026-03-06", "2026-04-04"]
    )]
    assert detect_recurring_series(txs) == detect_recurring_series(txs)


# ── Router integration ────────────────────────────────────────────────────────

def _account(db_conn, owner="Paul", name="Test"):
    import database
    return database.create_bank_account(db_conn, {
        "name": name, "account_type": "checking", "owner": owner,
        "bank": "Test", "iban": None, "currency": "EUR",
    })


def _insert_recurring_txns(db_conn, account_id, dates, amount=-9.99, counterparty="Netflix", iban="IE001"):
    for d in dates:
        db_conn.execute(
            """INSERT INTO bank_transactions
               (account_id, date, amount, description, counterparty, counterparty_iban,
                booking_type, original_category, is_transfer, split_ratio, imported_hash)
               VALUES (?,?,?,?,?,?,?,?,0,1.0,?)""",
            (account_id, d, amount, counterparty, counterparty, iban, "CARD", "Streaming", f"{counterparty}-{d}"),
        )
    db_conn.commit()


def test_detect_endpoint_creates_suggestions(client, db_conn):
    acct = _account(db_conn)
    _insert_recurring_txns(db_conn, acct, ["2026-01-05", "2026-02-05", "2026-03-06", "2026-04-04"])

    r = client.post("/api/banking/recurring/detect?owner=Paul")
    assert r.status_code == 200
    body = r.json()
    assert body["suggested"] == 1

    listed = client.get("/api/banking/recurring?owner=Paul&status=suggested").json()
    assert len(listed) == 1
    assert listed[0]["label"] == "Netflix"


def test_confirm_dismiss_round_trip(client, db_conn):
    acct = _account(db_conn)
    _insert_recurring_txns(db_conn, acct, ["2026-01-05", "2026-02-05", "2026-03-06", "2026-04-04"])
    client.post("/api/banking/recurring/detect?owner=Paul")
    series_id = client.get("/api/banking/recurring?owner=Paul&status=suggested").json()[0]["id"]

    r = client.patch(f"/api/banking/recurring/{series_id}", json={"status": "confirmed"})
    assert r.status_code == 200

    confirmed = client.get("/api/banking/recurring?owner=Paul&status=confirmed").json()
    assert any(s["id"] == series_id for s in confirmed)
    suggested = client.get("/api/banking/recurring?owner=Paul&status=suggested").json()
    assert not any(s["id"] == series_id for s in suggested)


def test_edit_label_and_category(client, db_conn):
    acct = _account(db_conn)
    _insert_recurring_txns(db_conn, acct, ["2026-01-05", "2026-02-05", "2026-03-06", "2026-04-04"])
    client.post("/api/banking/recurring/detect?owner=Paul")
    series_id = client.get("/api/banking/recurring?owner=Paul").json()[0]["id"]

    r = client.patch(f"/api/banking/recurring/{series_id}", json={"label": "My Netflix", "category": "Unterhaltung"})
    assert r.status_code == 200
    updated = client.get("/api/banking/recurring?owner=Paul").json()[0]
    assert updated["label"] == "My Netflix"
    assert updated["category"] == "Unterhaltung"


def test_delete_series(client, db_conn):
    acct = _account(db_conn)
    _insert_recurring_txns(db_conn, acct, ["2026-01-05", "2026-02-05", "2026-03-06", "2026-04-04"])
    client.post("/api/banking/recurring/detect?owner=Paul")
    series_id = client.get("/api/banking/recurring?owner=Paul").json()[0]["id"]

    r = client.delete(f"/api/banking/recurring/{series_id}")
    assert r.status_code == 200
    assert client.get("/api/banking/recurring?owner=Paul").json() == []


def test_patch_nonexistent_returns_404(client):
    r = client.patch("/api/banking/recurring/999999", json={"status": "confirmed"})
    assert r.status_code == 404


def test_delete_nonexistent_returns_404(client):
    r = client.delete("/api/banking/recurring/999999")
    assert r.status_code == 404


def test_invalid_status_returns_400(client, db_conn):
    acct = _account(db_conn)
    _insert_recurring_txns(db_conn, acct, ["2026-01-05", "2026-02-05", "2026-03-06", "2026-04-04"])
    client.post("/api/banking/recurring/detect?owner=Paul")
    series_id = client.get("/api/banking/recurring?owner=Paul").json()[0]["id"]

    r = client.patch(f"/api/banking/recurring/{series_id}", json={"status": "bogus"})
    assert r.status_code == 400


def test_redetect_never_changes_confirmed_status(client, db_conn):
    """Re-running detection after a series was confirmed must not silently
    flip it back to 'suggested' — only occurrence data refreshes."""
    acct = _account(db_conn)
    _insert_recurring_txns(db_conn, acct, ["2026-01-05", "2026-02-05", "2026-03-06", "2026-04-04"])
    client.post("/api/banking/recurring/detect?owner=Paul")
    series_id = client.get("/api/banking/recurring?owner=Paul").json()[0]["id"]
    client.patch(f"/api/banking/recurring/{series_id}", json={"status": "confirmed"})

    # New occurrence arrives, re-run detection
    _insert_recurring_txns(db_conn, acct, ["2026-05-05"])
    r = client.post("/api/banking/recurring/detect?owner=Paul")
    assert r.json()["refreshed"] == 1
    assert r.json()["suggested"] == 0

    still_confirmed = client.get("/api/banking/recurring?owner=Paul&status=confirmed").json()
    assert any(s["id"] == series_id for s in still_confirmed)


def test_owner_scoping_disjoint(client, db_conn):
    paul_acct = _account(db_conn, owner="Paul")
    lena_acct = _account(db_conn, owner="Lena")
    _insert_recurring_txns(db_conn, paul_acct, ["2026-01-05", "2026-02-05", "2026-03-06", "2026-04-04"])
    _insert_recurring_txns(db_conn, lena_acct, ["2026-01-10", "2026-02-10", "2026-03-10", "2026-04-10"],
                            counterparty="Spotify", iban="SE001")

    client.post("/api/banking/recurring/detect?owner=Paul")
    client.post("/api/banking/recurring/detect?owner=Lena")

    paul_series = client.get("/api/banking/recurring?owner=Paul").json()
    lena_series = client.get("/api/banking/recurring?owner=Lena").json()
    assert [s["label"] for s in paul_series] == ["Netflix"]
    assert [s["label"] for s in lena_series] == ["Spotify"]
