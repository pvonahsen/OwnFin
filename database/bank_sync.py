import sqlite3
from typing import Optional


# -- Bank sync connections ------------------------------------------------------
# Tracks linked external accounts (Enable Banking or FinTS) for automated,
# scheduled transaction sync. No bank credentials are ever stored here — see
# bank_sync/enable_banking.py and bank_sync/fints_client.py for how each
# provider's secrets are read from environment variables instead.

def get_bank_sync_connections(conn: sqlite3.Connection, owner: Optional[str] = None) -> list:
    if owner and owner != "all":
        rows = conn.execute(
            "SELECT * FROM bank_sync_connections WHERE owner=? ORDER BY id", (owner,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM bank_sync_connections ORDER BY owner, id"
        ).fetchall()
    return [dict(r) for r in rows]


def get_bank_sync_connection(conn: sqlite3.Connection, connection_id: int) -> Optional[dict]:
    row = conn.execute(
        "SELECT * FROM bank_sync_connections WHERE id=?", (connection_id,)
    ).fetchone()
    return dict(row) if row else None


def create_bank_sync_connection(conn: sqlite3.Connection, data: dict) -> int:
    payload = {
        "session_id": None,
        "account_id": None,
        "fints_login": None,
        "fints_endpoint": None,
        "consent_expires_at": None,
        "status": "active",
        **data,
    }
    cur = conn.execute(
        """INSERT INTO bank_sync_connections
           (owner, provider, institution_id, account_id_external, account_id,
            session_id, fints_login, fints_endpoint, consent_expires_at, status)
           VALUES (:owner, :provider, :institution_id, :account_id_external, :account_id,
                   :session_id, :fints_login, :fints_endpoint, :consent_expires_at, :status)""",
        payload,
    )
    conn.commit()
    return cur.lastrowid


def update_bank_sync_connection(conn: sqlite3.Connection, connection_id: int, data: dict) -> None:
    allowed = {"account_id", "session_id", "consent_expires_at", "last_synced_at", "status", "last_error"}
    fields = {k: v for k, v in data.items() if k in allowed}
    if not fields:
        return
    set_clause = ", ".join(f"{k}=:{k}" for k in fields) + ", updated_at=datetime('now')"
    fields["_id"] = connection_id
    conn.execute(f"UPDATE bank_sync_connections SET {set_clause} WHERE id=:_id", fields)
    conn.commit()


def delete_bank_sync_connection(conn: sqlite3.Connection, connection_id: int) -> None:
    conn.execute("DELETE FROM bank_sync_connections WHERE id=?", (connection_id,))
    conn.commit()


# -- Pending PSD2 authorizations -------------------------------------------------
# Correlates a consent redirect's `state` back to the owner/institution that
# started it, since the bank only echoes back `code` and `state`.

def create_pending_auth(conn: sqlite3.Connection, state: str, owner: str, institution_name: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO bank_sync_pending_auth (state, owner, institution_name) VALUES (?, ?, ?)",
        (state, owner, institution_name),
    )
    conn.commit()


def pop_pending_auth(conn: sqlite3.Connection, state: str) -> Optional[dict]:
    """Fetch and delete the pending-auth row for `state` (one-time use)."""
    row = conn.execute(
        "SELECT * FROM bank_sync_pending_auth WHERE state=?", (state,)
    ).fetchone()
    if not row:
        return None
    conn.execute("DELETE FROM bank_sync_pending_auth WHERE state=?", (state,))
    conn.commit()
    return dict(row)
