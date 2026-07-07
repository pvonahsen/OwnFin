"""Enable Banking (enablebanking.com) adapter for automated bank sync.

PSD2-licensed aggregator used to sync Tomorrow (and other neobank/traditional
bank) transactions without OwnFin itself needing to become a licensed AISP.
All credentials (application ID, private key) are read from environment
variables — never stored in the database or committed to the repo.

Setup: sign up at the Enable Banking Control Panel, register an application,
download its private key (a .pem file), and set:
  ENABLEBANKING_APP_ID, ENABLEBANKING_PRIVATE_KEY_PATH, ENABLEBANKING_REDIRECT_URL
See CLAUDE.md for the full setup walkthrough.
"""
import hashlib
import os
from datetime import date, datetime
from typing import Optional
from uuid import uuid4

_BASE_URL = "https://api.enablebanking.com"


def _read_certificate() -> Optional[str]:
    path = os.environ.get("ENABLEBANKING_PRIVATE_KEY_PATH")
    if not path or not os.path.exists(path):
        return None
    with open(path, "r") as f:
        return f.read()


class EnableBankingClient:
    """Thin wrapper around enablebanking_sdk, mapping its responses into
    OwnFin's standard bank_transactions row shape (see
    database.banking.ingest_bank_transaction_row)."""

    def __init__(self):
        self.app_id = os.environ.get("ENABLEBANKING_APP_ID")
        self.redirect_url = os.environ.get("ENABLEBANKING_REDIRECT_URL")
        self.certificate = _read_certificate()
        self._service = None

    def is_configured(self) -> bool:
        return bool(self.app_id and self.certificate and self.redirect_url)

    def _get_service(self):
        if self._service is None:
            from enablebanking_sdk import EnableBankingIntegration, EnableBankingService
            self._service = EnableBankingService(
                integration=EnableBankingIntegration(
                    base_url=_BASE_URL,
                    app_id=self.app_id,
                    certificate=self.certificate,
                )
            )
        return self._service

    def list_institutions(self, country: str) -> list:
        """Return [{name, country, maximum_consent_validity}] for the given
        ISO country code (e.g. 'DE', 'AT')."""
        from enablebanking_sdk.constants import PSUType
        aspsps = self._get_service().get_aspsps(country=country, psu_type=PSUType.PERSONAL)
        return [
            {"name": a.name, "country": a.country, "maximum_consent_validity": a.maximum_consent_validity}
            for a in aspsps
        ]

    def start_authorization(self, institution_name: str, country: str, state: Optional[str] = None) -> dict:
        """Begin the PSD2 consent flow. Returns {url, authorization_id, state} —
        redirect the user to `url`; they complete their bank login there and are
        sent back to ENABLEBANKING_REDIRECT_URL with `code` and `state` query
        parameters (nothing else — the bank only echoes back what it was given
        here, so callers needing to correlate the callback to an owner/
        institution must persist that themselves, keyed by `state`)."""
        from enablebanking_sdk.constants import PSUType

        service = self._get_service()
        aspsps = service.get_aspsps(country=country, psu_type=PSUType.PERSONAL)
        aspsp = next((a for a in aspsps if a.name == institution_name), None)
        if aspsp is None:
            raise ValueError(f"Institution '{institution_name}' not found for country '{country}'")

        state = state or uuid4().hex
        response = service.start_user_session(
            aspsp=aspsp,
            state=state,
            redirect_url=self.redirect_url,
            psu_type=PSUType.PERSONAL,
            language="en",
        )
        return {"url": response.url, "authorization_id": response.authorization_id, "state": state}

    def close_session(self, session_id: str) -> None:
        """Best-effort revoke of the PSD2 consent/session server-side, so
        removing a connection actually ends Enable Banking's read access
        instead of merely forgetting about it locally. Callers should treat
        failures as non-fatal — the local connection row is still deleted
        either way."""
        self._get_service().delete_user_session(session_id, psu_headers={})

    def complete_authorization(self, code: str) -> dict:
        """Exchange the redirect `code` for an active session. Returns
        {session_id, accounts: [{uid, iban, name, currency}], consent_expires_at}."""
        response = self._get_service().authorize_user_session(code)
        accounts = []
        for acc in response.accounts:
            iban = acc.account_id.iban if acc.account_id else None
            accounts.append({"uid": acc.uid, "iban": iban, "name": acc.name, "currency": acc.currency})
        consent_expires_at = getattr(response.access, "valid_until", None)
        return {
            "session_id": response.session_id,
            "accounts": accounts,
            "consent_expires_at": consent_expires_at,
        }

    def fetch_transactions(
        self,
        account_uid: str,
        date_from: date,
        date_to: date,
        own_ibans: Optional[set] = None,
    ) -> list:
        """Fetch transactions for one linked account, mapped to OwnFin's
        standard row shape."""
        own_ibans = own_ibans or set()
        transactions = self._get_service().get_account_transactions(
            account_uid=account_uid,
            date_from=datetime.combine(date_from, datetime.min.time()),
            date_to=datetime.combine(date_to, datetime.min.time()),
        )
        return [self._map_transaction(t, own_ibans) for t in transactions]

    @staticmethod
    def _map_transaction(t, own_ibans: set) -> dict:
        # Berlin Group/ISO 20022 convention: transaction_amount is unsigned,
        # sign is carried separately via credit_debit_indicator.
        is_debit = t.credit_debit_indicator == "DBIT"
        amount = t.transaction_amount.amount
        signed_amount = -amount if is_debit else amount

        counterparty_party = t.creditor if is_debit else t.debtor
        counterparty = counterparty_party.name if counterparty_party else None
        counterparty_iban = None
        for ident in (
            (getattr(counterparty_party, "organisation_id", None), getattr(counterparty_party, "private_id", None))
            if counterparty_party else ()
        ):
            if ident and str(getattr(ident, "scheme_name", "")).upper() == "IBAN":
                counterparty_iban = ident.identification
                break

        description = None
        if t.remittance_information:
            description = " ".join(t.remittance_information)
        elif t.note:
            description = t.note

        booking_date = t.booking_date or t.value_date or t.transaction_date

        dedup_key = t.entry_reference or f"{booking_date}|{signed_amount}|{description}"
        imported_hash = hashlib.sha256(dedup_key.encode()).hexdigest()

        return {
            "date": booking_date,
            "amount": signed_amount,
            "description": description,
            "counterparty": counterparty,
            "counterparty_iban": counterparty_iban,
            "booking_type": t.status,
            "original_category": "Andere",
            "is_transfer": int(bool(counterparty_iban) and counterparty_iban in own_ibans),
            "split_ratio": 1.0,
            "imported_hash": imported_hash,
        }
