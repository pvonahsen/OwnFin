"""
Tests for /api/auth (has-password, verify).

Key invariants:
- Passwords are stored hashed (via routers/settings.py POST), never plaintext
- verify() accepts the correct password against a hash, rejects wrong ones
- Legacy plaintext passwords (pre-hashing installs) still verify correctly
  and are opportunistically upgraded to a hash on first successful login
- Gemeinsam has no password concept — always passes
"""
import security


def test_has_password_false_when_unset(client):
    r = client.get("/api/auth/has-password?owner=Paul")
    assert r.status_code == 200
    assert r.json()["has_password"] is False


def test_has_password_true_after_setting(client):
    client.post("/api/settings?owner=Paul", json={"password": "hunter2"})
    r = client.get("/api/auth/has-password?owner=Paul")
    assert r.json()["has_password"] is True


def test_gemeinsam_has_no_password(client):
    r = client.get("/api/auth/has-password?owner=Gemeinsam")
    assert r.json()["has_password"] is False


def test_password_stored_hashed_not_plaintext(client, db_conn):
    client.post("/api/settings?owner=Paul", json={"password": "hunter2"})
    row = db_conn.execute("SELECT value FROM settings WHERE key='main_Paul'").fetchone()
    assert "hunter2" not in row["value"]
    assert "scrypt$" in row["value"]


def test_verify_accepts_correct_password(client):
    client.post("/api/settings?owner=Paul", json={"password": "hunter2"})
    r = client.post("/api/auth/verify", json={"owner": "Paul", "password": "hunter2"})
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_verify_rejects_wrong_password(client):
    client.post("/api/settings?owner=Paul", json={"password": "hunter2"})
    r = client.post("/api/auth/verify", json={"owner": "Paul", "password": "wrong"})
    assert r.status_code == 401


def test_verify_passes_when_no_password_set(client):
    r = client.post("/api/auth/verify", json={"owner": "Paul", "password": "anything"})
    assert r.status_code == 200


def test_verify_gemeinsam_always_passes(client):
    r = client.post("/api/auth/verify", json={"owner": "Gemeinsam", "password": "anything"})
    assert r.status_code == 200


# ── Legacy plaintext migration ───────────────────────────────────────────────

def test_legacy_plaintext_password_still_verifies(client, db_conn):
    import json
    db_conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        ("main_Paul", json.dumps({"password": "legacy-plain"})),
    )
    db_conn.commit()

    r = client.post("/api/auth/verify", json={"owner": "Paul", "password": "legacy-plain"})
    assert r.status_code == 200


def test_legacy_plaintext_password_upgraded_to_hash_on_login(client, db_conn):
    import json
    db_conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        ("main_Paul", json.dumps({"password": "legacy-plain"})),
    )
    db_conn.commit()

    client.post("/api/auth/verify", json={"owner": "Paul", "password": "legacy-plain"})

    row = db_conn.execute("SELECT value FROM settings WHERE key='main_Paul'").fetchone()
    stored = json.loads(row["value"])["password"]
    assert security.is_hashed(stored)
    assert security.verify_password("legacy-plain", stored)


def test_legacy_plaintext_wrong_password_rejected(client, db_conn):
    import json
    db_conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        ("main_Paul", json.dumps({"password": "legacy-plain"})),
    )
    db_conn.commit()

    r = client.post("/api/auth/verify", json={"owner": "Paul", "password": "wrong"})
    assert r.status_code == 401
