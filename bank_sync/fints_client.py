"""FinTS/HBCI adapter for automated bank sync (python-fints).

Genuinely self-hosted, zero-third-party: talks directly to the bank's own
FinTS server, no intermediary ever sees the data. Works for traditional banks
with a FinTS interface (e.g. DKB, Comdirect) — NOT for Tomorrow, which is an
app-only neobank without its own FinTS endpoint (use bank_sync.enable_banking
for that).

Requires a one-time product ID registration with Deutsche Kreditwirtschaft
(see CLAUDE.md for the registration link). Set FINTS_PRODUCT_ID. A PIN is
required per bank login; for unattended scheduled sync, set
FINTS_PIN_<connection_id> in the environment — omit it to require manual sync
only. A PIN is never stored in the database.

Field-mapping note: python-fints returns mt940- or CAMT-parsed transaction
objects whose exact field set can vary slightly by bank. The mapping below
uses the standard MT940 field names (verified against the installed mt940
library's tag processors) with graceful fallbacks; if your bank's response
doesn't populate a given field, verify against a live sandbox and adjust.
"""
import hashlib
import os
from datetime import date
from typing import Optional


def _extract(data: dict, *keys, default=None):
    for k in keys:
        if data.get(k) is not None:
            return data[k]
    return default


class FinTSNeedsTAN(Exception):
    """Raised when the bank requires an interactive TAN — sync can't complete
    unattended. Callers should set the connection's status to 'error' with
    this message so the UI can prompt for a manual, TAN-assisted sync."""


class FinTSClient:
    def __init__(self):
        self.product_id = os.environ.get("FINTS_PRODUCT_ID")

    def is_configured(self) -> bool:
        return bool(self.product_id)

    def pin_for_connection(self, connection_id: int) -> Optional[str]:
        return os.environ.get(f"FINTS_PIN_{connection_id}")

    def fetch_transactions(
        self,
        blz: str,
        login: str,
        pin: str,
        endpoint: str,
        date_from: date,
        date_to: date,
        own_ibans: Optional[set] = None,
    ) -> list:
        """Connect, fetch the first SEPA account's transactions for the date
        range, mapped to OwnFin's standard row shape. Raises FinTSNeedsTAN if
        the bank demands interactive 2FA (can't proceed unattended)."""
        from fints.client import FinTS3PinTanClient

        own_ibans = own_ibans or set()
        client = FinTS3PinTanClient(blz, login, pin, endpoint, product_id=self.product_id)
        with client:
            if client.init_tan_response:
                raise FinTSNeedsTAN(str(client.init_tan_response.challenge))

            accounts = client.get_sepa_accounts()
            if not accounts:
                return []

            raw_transactions = client.get_transactions(accounts[0], date_from, date_to)
            if client.init_tan_response:
                raise FinTSNeedsTAN(str(client.init_tan_response.challenge))

        return [self._map_transaction(t, own_ibans) for t in raw_transactions]

    @staticmethod
    def _map_transaction(t, own_ibans: set) -> dict:
        data = t.data if hasattr(t, "data") else dict(t)

        amount_obj = data.get("amount")
        amount = float(amount_obj.amount) if amount_obj is not None else 0.0

        booking_date = _extract(data, "date", "entry_date")
        description = _extract(data, "purpose", "additional_purpose")
        counterparty = _extract(data, "applicant_name")
        counterparty_iban = _extract(data, "gvc_applicant_iban")
        booking_type = _extract(data, "posting_text", "transaction_code")
        reference = _extract(data, "customer_reference")

        dedup_key = reference or f"{booking_date}|{amount}|{description}"
        imported_hash = hashlib.sha256(str(dedup_key).encode()).hexdigest()

        return {
            "date": str(booking_date) if booking_date else None,
            "amount": amount,
            "description": description,
            "counterparty": counterparty,
            "counterparty_iban": counterparty_iban,
            "booking_type": booking_type,
            "original_category": "Andere",
            "is_transfer": int(bool(counterparty_iban) and counterparty_iban in own_ibans),
            "split_ratio": 1.0,
            "imported_hash": imported_hash,
        }
