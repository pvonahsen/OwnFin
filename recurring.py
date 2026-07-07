"""Recurring/regular-expense detection — deterministic, no ML.

Suggest-and-confirm only: this module never writes to the database or marks
anything "confirmed". It takes a list of transactions and returns candidate
recurring series with a confidence score; the caller decides how to persist
or merge them against existing bank_recurring_series rows, and the user
always taps confirm/dismiss before a series is treated as real.

Algorithm: group by counterparty (IBAN, falling back to normalized name)
within the same signed direction (credit vs debit never mix) -> cluster
amounts within tolerance (median +/- 10% or +/- EUR2, whichever is larger, to
tolerate subscription price bumps and usage-based bills) -> within an amount
cluster, require >=3 occurrences with low coefficient-of-variation on the
date gaps, matching a known period bucket (weekly/monthly/quarterly/annual,
+/-20% tolerance). Biased toward false negatives over false positives, since
anything detected is only ever a suggestion.
"""
import statistics
from collections import defaultdict
from datetime import datetime, timedelta

_MIN_OCCURRENCES = 3
_AMOUNT_TOLERANCE_PCT = 0.10
_AMOUNT_TOLERANCE_MIN_EUR = 2.0
_INTERVAL_TOLERANCE_PCT = 0.20
_MAX_INTERVAL_CV = 0.35  # coefficient of variation ceiling for "regular enough"

_PERIOD_BUCKETS = [
    ("weekly", 7),
    ("monthly", 30),
    ("quarterly", 91),
    ("annual", 365),
]


def _normalize_counterparty_key(tx: dict) -> str:
    iban = (tx.get("counterparty_iban") or "").strip().upper()
    if iban:
        return f"iban:{iban}"
    name = (tx.get("counterparty") or tx.get("description") or "").strip().lower()
    return f"name:{name}"


def _cluster_amounts(indexed: list) -> list:
    """1D clustering: sort by amount, then greedily group consecutive values
    whose distance from the running cluster median stays within tolerance."""
    if not indexed:
        return []
    ordered = sorted(indexed, key=lambda pair: pair[1])
    clusters = []
    current = [ordered[0]]
    for item in ordered[1:]:
        median = statistics.median(c[1] for c in current)
        tolerance = max(abs(median) * _AMOUNT_TOLERANCE_PCT, _AMOUNT_TOLERANCE_MIN_EUR)
        if abs(item[1] - median) <= tolerance:
            current.append(item)
        else:
            clusters.append(current)
            current = [item]
    clusters.append(current)
    return clusters


def _closest_period_bucket(mean_gap_days: float):
    for name, days in _PERIOD_BUCKETS:
        if abs(mean_gap_days - days) <= days * _INTERVAL_TOLERANCE_PCT:
            return name, days
    return None


def detect_recurring_series(transactions: list) -> list:
    """transactions: dicts with at least id, date, amount, counterparty,
    counterparty_iban, description, custom_category/original_category,
    is_transfer. Transfers are excluded.

    Returns candidate series, most-confident first:
    [{counterparty_key, label, category, expected_amount, amount_tolerance,
      interval_days, period_name, confidence, next_expected_date,
      last_seen_date, occurrence_count, tx_ids}]
    """
    groups = defaultdict(list)
    for tx in transactions:
        if tx.get("is_transfer"):
            continue
        if not tx.get("date") or tx.get("amount") is None:
            continue
        key = _normalize_counterparty_key(tx)
        sign = "credit" if tx["amount"] >= 0 else "debit"
        groups[(key, sign)].append(tx)

    results = []
    for (key, _sign), txs in groups.items():
        if len(txs) < _MIN_OCCURRENCES:
            continue
        indexed = [(t, t["amount"]) for t in txs]
        for cluster in _cluster_amounts(indexed):
            if len(cluster) < _MIN_OCCURRENCES:
                continue

            cluster_txs = sorted((c[0] for c in cluster), key=lambda t: t["date"])
            dates = [datetime.strptime(t["date"][:10], "%Y-%m-%d") for t in cluster_txs]
            gaps = [(dates[i + 1] - dates[i]).days for i in range(len(dates) - 1)]
            if not gaps or any(g <= 0 for g in gaps):
                continue

            mean_gap = statistics.mean(gaps)
            cv = statistics.pstdev(gaps) / mean_gap
            bucket = _closest_period_bucket(mean_gap)
            if not bucket or cv > _MAX_INTERVAL_CV:
                continue
            period_name, interval_days = bucket

            amounts = [c[1] for c in cluster]
            expected_amount = statistics.median(amounts)
            amount_spread = (max(amounts) - min(amounts)) / abs(expected_amount) if expected_amount else 0.0
            confidence = max(0.0, min(1.0,
                (1 - cv) * min(1.0, len(cluster_txs) / 6) * (1 - min(amount_spread, 1.0) * 0.3)
            ))

            last_tx, last_date = cluster_txs[-1], dates[-1]
            next_expected = last_date + timedelta(days=interval_days)
            counterparty_name = (last_tx.get("counterparty") or last_tx.get("description") or key).strip()
            category = last_tx.get("custom_category") or last_tx.get("original_category") or "Andere"

            results.append({
                "counterparty_key": key,
                "label": counterparty_name or key,
                "category": category,
                "expected_amount": round(expected_amount, 2),
                "amount_tolerance": round(max(abs(expected_amount) * _AMOUNT_TOLERANCE_PCT, _AMOUNT_TOLERANCE_MIN_EUR), 2),
                "interval_days": interval_days,
                "period_name": period_name,
                "confidence": round(confidence, 3),
                "next_expected_date": next_expected.strftime("%Y-%m-%d"),
                "last_seen_date": last_date.strftime("%Y-%m-%d"),
                "occurrence_count": len(cluster_txs),
                "tx_ids": [t["id"] for t in cluster_txs if t.get("id") is not None],
            })

    results.sort(key=lambda r: -r["confidence"])
    return results
