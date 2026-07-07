"""Orchestrates a bank sync run for one connection: fetches transactions via
the appropriate provider adapter and ingests them through the same pipeline
CSV import uses (dedup + auto-categorization). Used by both
routers/bank_sync.py (manual trigger) and scheduler.py (daily automated job).
"""
import logging
from datetime import date, datetime, timedelta
from typing import Optional

import database

from .enable_banking import EnableBankingClient
from .fints_client import FinTSClient, FinTSNeedsTAN

logger = logging.getLogger(__name__)

_LOOKBACK_DAYS_FIRST_SYNC = 30
_LOOKBACK_OVERLAP_DAYS = 3  # re-fetch a few days on every sync to catch late-settling transactions


def _sync_window(connection: dict) -> tuple:
    today = date.today()
    if connection.get("last_synced_at"):
        last = datetime.fromisoformat(connection["last_synced_at"]).date()
        date_from = last - timedelta(days=_LOOKBACK_OVERLAP_DAYS)
    else:
        date_from = today - timedelta(days=_LOOKBACK_DAYS_FIRST_SYNC)
    return date_from, today


def run_connection_sync(conn, connection: dict, pin: Optional[str] = None) -> dict:
    """Fetch and ingest transactions for one connection.
    Returns {imported, skipped}. Raises on hard failures — callers should
    catch and record connection.status/last_error."""
    provider = connection["provider"]
    own_ibans = database.get_own_account_ibans(conn)
    rules = database.get_cat_rules(conn)
    date_from, date_to = _sync_window(connection)

    if provider == "enablebanking":
        client = EnableBankingClient()
        if not client.is_configured():
            raise RuntimeError("Enable Banking is not configured (ENABLEBANKING_APP_ID / private key missing)")
        rows = client.fetch_transactions(
            connection["account_id_external"], date_from, date_to, own_ibans=own_ibans,
        )
    elif provider == "fints":
        client = FinTSClient()
        if not client.is_configured():
            raise RuntimeError("FinTS is not configured (FINTS_PRODUCT_ID missing)")
        effective_pin = pin or client.pin_for_connection(connection["id"])
        if not effective_pin:
            raise RuntimeError("No PIN available — set FINTS_PIN_<id> or provide one for a manual sync")
        rows = client.fetch_transactions(
            connection["institution_id"], connection["fints_login"], effective_pin,
            connection["fints_endpoint"], date_from, date_to, own_ibans=own_ibans,
        )
    else:
        raise ValueError(f"Unknown bank sync provider: {provider}")

    account_id = connection.get("account_id")
    if not account_id:
        raise RuntimeError("Connection has no linked local account — reconnect to relink")

    imported, skipped = 0, 0
    for row in rows:
        result = database.ingest_bank_transaction_row(conn, rules, account_id, row)
        if result is None:
            skipped += 1
        else:
            imported += 1
    conn.commit()

    database.update_bank_sync_connection(conn, connection["id"], {
        "last_synced_at": datetime.now().isoformat(),
        "status": "active",
        "last_error": None,
    })
    return {"imported": imported, "skipped": skipped}


def run_all_active_connections(conn) -> dict:
    """Scheduled entry point: sync every active connection. Per-connection
    failures are caught and recorded, not raised, so one broken connection
    doesn't block the others."""
    connections = database.get_bank_sync_connections(conn)
    total_imported, total_skipped, errors = 0, 0, 0
    for connection in connections:
        if connection["status"] != "active":
            continue
        try:
            result = run_connection_sync(conn, connection)
            total_imported += result["imported"]
            total_skipped += result["skipped"]
        except FinTSNeedsTAN as e:
            errors += 1
            database.update_bank_sync_connection(conn, connection["id"], {
                "status": "error", "last_error": f"TAN required: {e}",
            })
            logger.warning(f"Bank sync connection {connection['id']} needs a TAN — skipped in scheduled run")
        except Exception as e:
            errors += 1
            database.update_bank_sync_connection(conn, connection["id"], {
                "status": "error", "last_error": str(e),
            })
            logger.error(f"Bank sync connection {connection['id']} failed: {e}")
    logger.info(f"Bank sync: {total_imported} imported, {total_skipped} skipped, {errors} connection errors")
    return {"imported": total_imported, "skipped": total_skipped, "errors": errors}
