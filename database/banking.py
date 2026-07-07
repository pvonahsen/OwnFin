import sqlite3
from typing import Optional


# -- Own Accounts (own IBANs for transfer detection) --------------------------

def get_own_accounts(conn):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM own_accounts ORDER BY id"
    ).fetchall()]


def add_own_account(conn, iban: str, label: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO own_accounts (iban, label) VALUES (?, ?)", (iban.strip(), label.strip())
    )
    conn.commit()
    return cur.lastrowid


def delete_own_account(conn, account_id: int) -> None:
    conn.execute("DELETE FROM own_accounts WHERE id=?", (account_id,))
    conn.commit()


def get_own_account_ibans(conn) -> set:
    rows = conn.execute("SELECT iban FROM own_accounts").fetchall()
    return {r["iban"] for r in rows}


# -- Bank Accounts ------------------------------------------------------------

def get_bank_accounts(conn, owner=None):
    if not owner or owner == "all":
        rows = conn.execute(
            "SELECT * FROM bank_accounts WHERE is_active=1 ORDER BY id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM bank_accounts WHERE owner=? AND is_active=1 ORDER BY id",
            (owner,),
        ).fetchall()
    return [dict(r) for r in rows]


def create_bank_account(conn, data):
    cur = conn.execute(
        """INSERT INTO bank_accounts (name, account_type, owner, bank, iban, currency)
           VALUES (:name, :account_type, :owner, :bank, :iban, :currency)""",
        data,
    )
    conn.commit()
    return cur.lastrowid


# -- Bank Transactions --------------------------------------------------------

def _resolve_gemeinsam_members(conn: sqlite3.Connection) -> list:
    """Individual owners that make up the 'Gemeinsam' aggregate, via
    users.member_ids (same lookup pattern as database.planning.get_settings_gemeinsam)."""
    try:
        row = conn.execute("SELECT member_ids FROM users WHERE id='Gemeinsam'").fetchone()
        if row and row["member_ids"]:
            return row["member_ids"].split(",")
    except Exception:
        pass
    return []


def _owner_condition(conn: sqlite3.Connection, owner: str, include_individual: bool) -> tuple:
    """Build the (sql_fragment, params) for filtering by owner. For
    owner='Gemeinsam': defaults to the literal joint account only, matching
    the account it was actually imported/synced into; include_individual=True
    additionally sums in each member's individual accounts."""
    if owner != "Gemeinsam":
        return "a.owner=?", [owner]
    if not include_individual:
        return "a.owner='Gemeinsam'", []
    owners = ["Gemeinsam"] + _resolve_gemeinsam_members(conn)
    placeholders = ",".join("?" * len(owners))
    return f"a.owner IN ({placeholders})", owners


def get_bank_transactions(
    conn,
    account_id=None,
    owner=None,
    from_date=None,
    to_date=None,
    category=None,
    search=None,
    include_transfers=True,
    include_individual=False,
    limit=500,
    offset=0,
):
    conditions, params = [], []
    if account_id:
        conditions.append("t.account_id=?")
        params.append(account_id)
    if owner and owner != "all":
        cond, owner_params = _owner_condition(conn, owner, include_individual)
        conditions.append(cond)
        params += owner_params
    if from_date:
        conditions.append("t.date>=?")
        params.append(from_date)
    if to_date:
        conditions.append("t.date<=?")
        params.append(to_date)
    if category:
        conditions.append("COALESCE(t.custom_category, t.original_category)=?")
        params.append(category)
    if search:
        conditions.append("(t.description LIKE ? OR t.counterparty LIKE ?)")
        params += [f"%{search}%", f"%{search}%"]
    if not include_transfers:
        conditions.append("t.is_transfer=0")

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    if limit and limit > 0:
        query_sql = f"""SELECT t.*, a.name AS account_name, a.owner AS owner
            FROM bank_transactions t
            JOIN bank_accounts a ON t.account_id=a.id
            {where}
            ORDER BY t.date DESC, t.id DESC
            LIMIT ? OFFSET ?"""
        rows = conn.execute(query_sql, params + [limit, offset]).fetchall()
    else:
        query_sql = f"""SELECT t.*, a.name AS account_name, a.owner AS owner
            FROM bank_transactions t
            JOIN bank_accounts a ON t.account_id=a.id
            {where}
            ORDER BY t.date DESC, t.id DESC"""
        rows = conn.execute(query_sql, params).fetchall()
    return [dict(r) for r in rows]


def upsert_bank_transaction(conn, data):
    if data.get("imported_hash"):
        exists = conn.execute(
            "SELECT id FROM bank_transactions WHERE imported_hash=? AND account_id=?",
            (data["imported_hash"], data["account_id"]),
        ).fetchone()
        if exists:
            return None
    cur = conn.execute(
        """INSERT INTO bank_transactions
           (account_id, date, amount, description, counterparty, counterparty_iban,
            booking_type, original_category, custom_category, is_transfer, split_ratio, imported_hash)
           VALUES (:account_id, :date, :amount, :description, :counterparty,
                   :counterparty_iban, :booking_type, :original_category,
                   :custom_category, :is_transfer, :split_ratio, :imported_hash)""",
        {**data, "custom_category": data.get("custom_category")},
    )
    return cur.lastrowid


def ingest_bank_transaction_row(conn, rules, account_id, row: dict) -> Optional[int]:
    """Apply auto-categorization rules and insert a transaction row — shared by
    CSV import and automated bank sync so both paths dedup/categorize identically.
    `row` must have: date, amount, description, counterparty, counterparty_iban,
    booking_type, original_category, is_transfer, split_ratio, imported_hash.
    Returns the new transaction id, or None if it was already imported (dedup hit)."""
    auto_cat = apply_cat_rule_to_tx(rules, row) if rules else None
    tx_data = {
        "account_id": account_id,
        "date": row["date"],
        "amount": row["amount"],
        "description": row.get("description"),
        "counterparty": row.get("counterparty"),
        "counterparty_iban": row.get("counterparty_iban"),
        "booking_type": row.get("booking_type"),
        "original_category": row.get("original_category"),
        "custom_category": auto_cat,
        "is_transfer": row.get("is_transfer", 0),
        "split_ratio": row.get("split_ratio", 1.0),
        "imported_hash": row.get("imported_hash"),
    }
    return upsert_bank_transaction(conn, tx_data)


def update_bank_transaction(conn, tx_id, data):
    allowed = {"custom_category", "split_ratio", "notes", "is_transfer"}
    fields = {k: v for k, v in data.items() if k in allowed}
    if not fields:
        return
    set_clause = ", ".join(f"{k}=:{k}" for k in fields)
    fields["_id"] = tx_id
    conn.execute(f"UPDATE bank_transactions SET {set_clause} WHERE id=:_id", fields)
    conn.commit()


def delete_bank_transaction(conn, tx_id):
    conn.execute("DELETE FROM bank_transactions WHERE id=?", (tx_id,))
    conn.commit()


# -- Bank Categories ----------------------------------------------------------

def get_bank_categories(conn):
    rows = conn.execute("SELECT * FROM bank_categories ORDER BY type, name").fetchall()
    return [dict(r) for r in rows]


def upsert_bank_category(conn, name, data):
    conn.execute(
        """INSERT INTO bank_categories (name, type, color, icon, split_default, bucket)
           VALUES (:name, :type, :color, :icon, :split_default, :bucket)
           ON CONFLICT(name) DO UPDATE SET
               type=excluded.type, color=excluded.color,
               icon=excluded.icon, split_default=excluded.split_default,
               bucket=excluded.bucket""",
        {"name": name, "bucket": "guilt", **data},
    )
    conn.commit()


def set_category_bucket(conn, name: str, bucket: str) -> None:
    conn.execute("UPDATE bank_categories SET bucket=? WHERE name=?", (bucket, name))
    conn.commit()


# -- Bank Budgets -------------------------------------------------------------

def get_bank_budgets(conn, month, owner: str):
    """Return merged budgets: month-specific entries take priority over templates."""
    # Fetch month-specific entries
    month_rows = conn.execute(
        "SELECT * FROM bank_budgets WHERE month=? AND owner=? ORDER BY category",
        (month, owner),
    ).fetchall()
    month_map = {r["category"]: dict(r) for r in month_rows}

    # Fetch templates (month='template')
    template_rows = conn.execute(
        "SELECT * FROM bank_budgets WHERE month='template' AND owner=? ORDER BY category",
        (owner,),
    ).fetchall()

    # Merge: templates fill in gaps where no month-specific entry exists
    result = dict(month_map)
    for r in template_rows:
        cat = r["category"]
        if cat not in result:
            entry = dict(r)
            entry["is_template"] = True
            result[cat] = entry

    # Mark month-specific ones explicitly
    for cat in month_map:
        result[cat].setdefault("is_template", False)

    return sorted(result.values(), key=lambda x: x["category"])


def get_bank_budget_templates(conn, owner: str):
    rows = conn.execute(
        "SELECT * FROM bank_budgets WHERE month='template' AND owner=? ORDER BY category",
        (owner,),
    ).fetchall()
    return [dict(r) for r in rows]


def upsert_bank_budget(conn, category, owner, month, amount):
    conn.execute(
        """INSERT INTO bank_budgets (category, owner, month, amount) VALUES (?,?,?,?)
           ON CONFLICT(category, owner, month) DO UPDATE SET amount=excluded.amount""",
        (category, owner, month, amount),
    )
    conn.commit()


# -- Auto-categorization rules ------------------------------------------------

def get_cat_rules(conn):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM bank_cat_rules ORDER BY priority DESC, id"
    ).fetchall()]


def upsert_cat_rule(conn, keyword, field, match_type, category, priority=0, rule_id=None):
    if rule_id:
        conn.execute(
            "UPDATE bank_cat_rules SET keyword=?, field=?, match_type=?, category=?, priority=? WHERE id=?",
            (keyword, field, match_type, category, priority, rule_id),
        )
    else:
        conn.execute(
            "INSERT INTO bank_cat_rules (keyword, field, match_type, category, priority) VALUES (?,?,?,?,?)",
            (keyword, field, match_type, category, priority),
        )
    conn.commit()


def delete_cat_rule(conn, rule_id):
    conn.execute("DELETE FROM bank_cat_rules WHERE id=?", (rule_id,))
    conn.commit()


def apply_cat_rule_to_tx(rules, tx: dict) -> Optional[str]:
    """Return the first matching category for a transaction, or None."""
    desc = (tx.get("description") or "").lower()
    cp = (tx.get("counterparty") or "").lower()
    btype = (tx.get("booking_type") or "").lower()
    field_map = {"description": desc, "counterparty": cp, "booking_type": btype}
    for rule in rules:
        target = field_map.get(rule["field"], desc)
        kw = rule["keyword"].lower()
        mt = rule.get("match_type", "contains")
        if mt == "contains" and kw in target:
            return rule["category"]
        elif mt == "exact" and kw == target:
            return rule["category"]
        elif mt == "startswith" and target.startswith(kw):
            return rule["category"]
    return None


def apply_cat_rules_to_all(conn, overwrite=False) -> int:
    """Apply all rules to existing transactions. Returns count of updated rows."""
    rules = get_cat_rules(conn)
    if not rules:
        return 0
    query = "SELECT id, description, counterparty, booking_type, custom_category FROM bank_transactions"
    if not overwrite:
        query += " WHERE custom_category IS NULL OR custom_category = ''"
    txns = [dict(r) for r in conn.execute(query).fetchall()]
    updated = 0
    for tx in txns:
        cat = apply_cat_rule_to_tx(rules, tx)
        if cat:
            conn.execute("UPDATE bank_transactions SET custom_category=? WHERE id=?", (cat, tx["id"]))
            updated += 1
    conn.commit()
    return updated


# -- Cashflow -----------------------------------------------------------------

def get_bank_cashflow(conn, owner=None, months=12, include_individual=False):
    from datetime import date, timedelta
    start = str((date.today().replace(day=1) - timedelta(days=months * 30)).replace(day=1))

    owner_filter = ""
    params = [start]
    if owner and owner != "all":
        cond, owner_params = _owner_condition(conn, owner, include_individual)
        owner_filter = f"AND {cond}"
        params += owner_params

    rows = conn.execute(
        f"""SELECT strftime('%Y-%m', t.date) AS month,
                   SUM(CASE WHEN t.amount > 0 THEN t.amount * t.split_ratio ELSE 0 END) AS income,
                   SUM(CASE WHEN t.amount < 0 THEN t.amount * t.split_ratio ELSE 0 END) AS expenses
            FROM bank_transactions t
            JOIN bank_accounts a ON t.account_id=a.id
            WHERE t.date >= ? AND t.is_transfer=0 {owner_filter}
            GROUP BY month
            ORDER BY month""",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


# -- Recurring series (Phase 1: suggest-and-confirm regular-expense detection) -

def get_recurring_series(conn: sqlite3.Connection, owner: str, status: Optional[str] = None) -> list:
    conditions, params = ["owner=?"], [owner]
    if status:
        conditions.append("status=?")
        params.append(status)
    where = " AND ".join(conditions)
    rows = conn.execute(
        f"SELECT * FROM bank_recurring_series WHERE {where} ORDER BY confidence DESC, id",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_recurring_series_by_id(conn: sqlite3.Connection, series_id: int) -> Optional[dict]:
    row = conn.execute("SELECT * FROM bank_recurring_series WHERE id=?", (series_id,)).fetchone()
    return dict(row) if row else None


def upsert_recurring_series(conn: sqlite3.Connection, owner: str, candidate: dict) -> int:
    """Insert a new suggestion, or refresh an existing series' occurrence data
    (confidence/next_expected_date/last_seen_date) — never touches `status`,
    so a previously confirmed or dismissed series stays that way regardless
    of what a later detection run finds."""
    existing = conn.execute(
        "SELECT id FROM bank_recurring_series WHERE owner=? AND counterparty_key=? AND category IS ?",
        (owner, candidate["counterparty_key"], candidate.get("category")),
    ).fetchone()
    if existing:
        conn.execute(
            """UPDATE bank_recurring_series SET
                   expected_amount=:expected_amount, amount_tolerance=:amount_tolerance,
                   interval_days=:interval_days, confidence=:confidence,
                   next_expected_date=:next_expected_date, last_seen_date=:last_seen_date,
                   updated_at=datetime('now')
               WHERE id=:_id""",
            {**candidate, "_id": existing["id"]},
        )
        series_id = existing["id"]
    else:
        cur = conn.execute(
            """INSERT INTO bank_recurring_series
               (owner, label, counterparty_key, category, expected_amount, amount_tolerance,
                interval_days, confidence, next_expected_date, last_seen_date)
               VALUES (:owner, :label, :counterparty_key, :category, :expected_amount, :amount_tolerance,
                       :interval_days, :confidence, :next_expected_date, :last_seen_date)""",
            {**candidate, "owner": owner},
        )
        series_id = cur.lastrowid
    conn.commit()
    return series_id


def set_recurring_series_members(conn: sqlite3.Connection, series_id: int, tx_ids: list) -> None:
    conn.execute("DELETE FROM bank_recurring_members WHERE series_id=?", (series_id,))
    for tx_id in tx_ids:
        conn.execute(
            "INSERT OR IGNORE INTO bank_recurring_members (series_id, tx_id) VALUES (?, ?)",
            (series_id, tx_id),
        )
    conn.commit()


def update_recurring_series(conn: sqlite3.Connection, series_id: int, data: dict) -> None:
    allowed = {"label", "category", "status"}
    fields = {k: v for k, v in data.items() if k in allowed}
    if not fields:
        return
    set_clause = ", ".join(f"{k}=:{k}" for k in fields) + ", updated_at=datetime('now')"
    fields["_id"] = series_id
    conn.execute(f"UPDATE bank_recurring_series SET {set_clause} WHERE id=:_id", fields)
    conn.commit()


def delete_recurring_series(conn: sqlite3.Connection, series_id: int) -> None:
    conn.execute("DELETE FROM bank_recurring_series WHERE id=?", (series_id,))
    conn.commit()
