# Changelog

All notable changes to OwnFin are documented here.

---

## [2.8.11-beta] — 2026-07-07

### Security
- **Removed CORS wildcard** (closes #32): the API no longer sends `Access-Control-Allow-Origin: *`, which previously let any website's JavaScript read API responses from a LAN-reachable instance. No cross-origin access was ever legitimately needed — the frontend is same-origin in production and the Vite dev server proxies `/api` server-side. Set `CORS_ALLOWED_ORIGIN` (one exact origin) only if you have a genuine cross-origin setup.
- **Settings password now hashed at rest** instead of plaintext (`hashlib.scrypt`, new `security.py`), with automatic upgrade of any existing plaintext password on next successful login.
- **Fixed**: settings saves that don't explicitly include a password (i.e. almost every settings UI in the app, since `GET /api/settings` never returns it) no longer silently erase a previously-set password.
- **Optional API auth, covering the whole app** (closes #40, revised from the original `/api/*`-only + bearer-token-in-bundle design, which was extractable from the built JS bundle): set `API_AUTH_TOKEN` to require credentials on every request — the static frontend bundle included. Browsers handle it natively (HTTP Basic Auth login prompt, credentials auto-attached afterward, no build config needed); scripts can send a Bearer token instead. Off by default (HA add-on installs already get access control from HA Ingress).

---

## [2.8.7-beta] — 2026-07-07

### Added
- **Automated bank sync (Phase 0)**: scheduled daily transaction import, no manual CSV export needed once connected — fully opt-in, CSV import remains the zero-setup default
  - **Enable Banking** integration for Tomorrow (and most EU banks): PSD2-licensed aggregator, free for accounts you link yourself. Settings → Connected accounts → pick your bank → authorize via your bank's own login
  - **FinTS/HBCI** integration for traditional banks (DKB, Comdirect): genuinely self-hosted, zero third party — talks directly to your bank's FinTS server. Requires a one-time Deutsche Kreditwirtschaft product ID registration
  - New `GET/POST /api/banking/sync/*` endpoints; new `daily_bank_sync` scheduler job
  - Both providers' credentials are read from environment variables only — never stored in the database or committed to the repo (`.gitignore` hardened accordingly: `*.pem`, `*.key`, `.env.*`, `secrets/`)
- **Shared ingestion pipeline**: `database.banking.ingest_bank_transaction_row()` — CSV import and automated sync now dedup and auto-categorize identically, regardless of source
- **Expanded test suite**: 30 new tests (160 total) covering the ingestion pipeline, both provider adapters' transaction mapping, the sync runner, and the full sync router including the PSD2 consent redirect flow — all provider calls mocked

---

## [2.8.6-beta] — 2026-06-01

### Added
- **Historical cash tracking**: new `broker_cash_history` table records one snapshot per `(owner, broker, date)` whenever `upsert_broker_cash` is called; `GET /api/portfolio/broker_cash/history?owner=X&days=N` returns `[{date, total_balance}]` aggregated across all brokers
- **Expanded test suite**: 16 new tests (130 total) covering sparplan edit, sparplan execute → transaction, checkin owner isolation, checkin total invariant, realized gains configurable KeSt rate, `dividend_reinvested` exclusion, transactions limit, `update-sale-price` endpoint, and all broker_cash_history paths

---

## [2.8.5-beta] — 2026-06-01

### Fixed
- **Currency conversion via ISIN**: `_try_symbol(isin)` now passes the original ticker to `_to_eur` so LSE (`.L` → GBX÷100×GBP/EUR) and HK (`.HK` → HKD×rate) conversions still apply when price is fetched via ISIN fallback
- **Gemeinsam monthly income**: `get_settings_gemeinsam()` now sums `monthly_income` across members (was missing from the summed-fields list)
- **Budget surplus display**: `budgetDelta` replaces the clamped `remaining`; GiroHero now shows "Übrig: €X" (green) or "Überzogen: €X" (red) below the stacked bar

### Added
- **Ticker auto-heal**: when the stored ticker fails but ISIN lookup succeeds during price sync, `_heal_ticker()` queries OpenFIGI and updates `positions.ticker` so the next sync uses the correct ticker directly
- **Cash balance manual override**: new `cash_override` setting (default 0); when set, takes priority over auto-imported broker cash; exposed in Settings → Giro & Household
- **Sync error summary in Settings**: Price data section shows a ⚠ count + position list when the last sync left any errors; reloads automatically after each sync
- **In-progress badge**: GiroHero shows a coloured "LAUFEND / IN PROGRESS" chip on the current month/year period

---

## [2.8.4-beta] — 2026-05-29

### Added
- **ISIN price fallback**: `fetch_price()` now tries the stored ticker first; if Yahoo Finance returns nothing, it retries using the position's ISIN directly — Yahoo accepts ISINs for most European securities
- **Sync error tracking**: failed price fetches are written to `positions.last_sync_error`; successful fetches clear it
- **Sync error indicator**: Portfolio position list shows a ⚠ badge (hover for details) next to any position whose last price sync failed

---

## [2.8.3-beta] — 2026-05-29

### Added
- **Monthly net income setting**: new `monthly_income` field in Settings → Giro & Household; when set, turns percentage targets into absolute € amounts
- **Absolute budget targets in Big 4**: bucket cards now show `€actual / €target` (e.g. `€842 / €1.500`) when income is configured; progress bar and over-budget highlight use the absolute amounts; percentage view unchanged when no income is set
- Slider labels in Giro settings also preview the € equivalent while dragging (e.g. `50% · €1.500`)

### Fixed
- Budget baseline uses configured `monthly_income` (not transaction income) so the display is correct even before the paycheck arrives at month-end

---

## [2.8.2-beta] — 2026-05-27

### Fixed
- `bucketOfDynamic()` fell back to `'guilt'` instead of delegating to `bucketOf()` — all unmatched categories now get the correct bucket assignment
- Default categories (23 total) were never seeded on existing installs that already had 2+ rows in `bank_categories`; new `seed_default_categories_v1` migration seeds all missing defaults on next startup
- Phase end-date picker was disabled when `ref_month` is not configured; picker now always interactive (falls back to current month)

---

## [2.8.1] — 2026-05-24

### Fixed
- `currentPhaseMo()` crash (`TypeError: can't access property "split"`) on fresh install when `ref_month` is not yet configured in Settings

---

## [2.8.0] — 2026-05-24

### Added
- `CHANGELOG.md` — release history surfaced in HA Supervisor add-on info tab
- `logo.png` — add-on icon (512×512)
- Updated CI: `check-port` job now validates port in both `run.sh` and `config.json`
- New `check-release` CI job blocks any PR to `main` that is missing a version bump in `config.json` or an update to `CHANGELOG.md`

### Fixed
- `config.json` slug corrected from `finance_tracker` → `ownfin`
- `main` branch port restored to 8000 in both `run.sh` and `config.json`

---

## [2.7.0] — 2026-05-23

### Added
- **Transaction dedup by ISIN**: `transaction_exists()` now matches by `(ISIN, date, price×units)` — robust across position re-creation; falls back to `position_id` if no ISIN is set
- **Configurable tax rate**: `capital_gains_tax_rate` field in settings (default 0.275); `routers/realized_gains.py` reads it instead of hardcoded 27.5%
- **Configurable scheduler**: `scheduler_timezone` and `scheduler_sync_time` fields in settings (defaults: `Europe/Vienna`, `20:00`); `scheduler.py` reads these on startup

### Changed
- Retired Siemens-specific migration helpers (`_migrate_siemens_position`, `_migrate_split_siemens_smp`, `_migrate_certificate_asset_class`) — now no-ops; IDs remain registered
- `DEFAULT_SETTINGS` contains no personal dates or amounts

---

## [2.6.0] — 2026-05-23

### Added
- **Own accounts config**: new `own_accounts` table `(id, iban, label)`; replaces hardcoded `_OWN_POCKET_IBANS` constant
- **`GET/POST /api/banking/own-accounts`** and **`DELETE /api/banking/own-accounts/{id}`** — full CRUD
- GiroTab settings modal: Own Accounts editor (list, add by IBAN + label, delete by row)

### Changed
- CSV import transfer detection queries `own_accounts` table instead of hardcoded IBANs

---

## [2.5.0] — 2026-05-23

### Added
- **Configurable savings phases**: new `phases` table `(owner, phase_index, name, duration_months, monthly_savings)`; last phase has `duration_months=NULL` (runs to goal)
- **`POST /api/phases?owner=X`** — save 1–4 phases with validation
- **`GET /api/settings`** now includes `phases` array
- SettingsSheet: dynamic phases editor replaces hardcoded `sp0–sp3/ph0/ph1/ph3` sliders

### Changed
- `calculations.py`: `savings_for_month`, `ph3_boundary`, `get_phase_annotations`, `calc_projection` all accept phases list
- `calculations.js`: `spForM`, `ph3Boundary`, `phaseAnnotations`, `calcProjMonthly` all accept phases list
- Phase boundary labels use user-defined names instead of hardcoded German strings
- ProjektionTab scenario compare overrides `phases[0]/phases[1]` monthly savings

### Migrated
- Existing `sp0–sp3/ph0/ph1/ph3` settings rows auto-converted to phases on first run

---

## [2.3.1] — 2026-05-23

### Added
- **Transaction delete UI restored**: position sheet "Transaktionen" tab lists all transactions with a per-row delete button (backend `DELETE /api/transactions/{id}` already existed)
- `repository.yaml` — required by HA Supervisor for valid add-on repo recognition
- `.githooks/` — `post-checkout`/`post-merge` auto-set port; `pre-push` blocks wrong port
- CI `check-port` job validates port on every push

### Notes
- HA version detection uses `version` field in `config.json` only (no GitHub releases/tags)
- Dev branch trackable by adding repo URL with `#dev` suffix

---

## [2.3.0] — 2026-05-22

### Added
- **ISIN → ticker auto-lookup** (`isin_lookup.py`): queries OpenFIGI API on new position creation; prefers XETRA ("GY"), falls back to any known exchange
- `database/` package: `core.py`, `portfolio.py`, `planning.py`, `banking.py`, `broker_cash.py`, `__init__.py`

### Changed
- `_init_defaults` and `_migrate_new_positions` are no-ops — fresh installs start empty
- `DEFAULT_SETTINGS.cash` = 0 for new installs
- CI: Node.js 20 → 24 (`actions/checkout@v5`, `setup-node@v5`, `setup-python@v6`, `node:24-alpine`)
- Docker build check runs on `dev` branch pushes as well

### Tests
- 108 backend tests (was 81): new `test_settings.py` (15), `test_broker_cash.py` (8), banking categories/rules (18)
