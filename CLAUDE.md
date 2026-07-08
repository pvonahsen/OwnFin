# OwnFin — Developer Guide

## Current Version: 2.8.11-beta (dev) / 2.8.1 (main)

> **Versioning convention**: Milestone-based, not strict semver. MAJOR = significant redesign or feature epoch. MINOR = new feature. PATCH = bug fix. No external API consumers, so breaking-change semantics don't apply.

> **For Claude Code sessions (web + desktop):** This file is the shared memory between sessions. Update it whenever you make a significant architectural change, add a new table, change a key business rule, or alter an API contract. Commit it with the same PR as the change so the next session always has accurate context.

## Recent Changes (update this section with each session)

### v2.8.11-beta — 2026-07-07 — Security: CORS wildcard removal + password hashing + optional API auth (issue #32)
- **CORS wildcard removed**: `main.py` no longer registers `CORSMiddleware` with `allow_origins=["*"]` by default. The frontend is served same-origin in production and the Vite dev server proxies `/api` server-side (`frontend/vite.config.js`), so no legitimate cross-origin browser access was ever needed — the wildcard let any website's JS `fetch()` the API from the LAN and read the full response. Set `CORS_ALLOWED_ORIGIN` (one exact origin, never a wildcard) only if a genuinely different frontend origin is required.
- **Settings password now hashed**: new top-level `security.py` (`hash_password`/`verify_password`/`is_hashed`, stdlib `hashlib.scrypt`, no new dependency). `routers/settings.py::write_settings` hashes on set; `routers/auth.py::verify` compares against the hash, with a legacy-plaintext fallback that opportunistically upgrades old installs' plaintext password to a hash on next successful login.
- **Fixed adjacent bug found while touching this code**: `GET /api/settings` strips `password` from its response, and `save_settings` replaces the whole JSON blob — so *any* settings save via the app's typical "fetch current, change one field, POST" pattern (nearly every settings UI: GiroSettings, ProjektionSettings, bucket colors, …) silently wiped a previously-set password, since the round-tripped payload never included it. `write_settings` now re-injects the currently-stored (hashed) password when the incoming payload doesn't include a `password` key at all — explicit empty string still clears it.
- **Optional API auth covering every route, not just `/api/*`** (issue #40, revised from the original bearer-only design): new `API_AUTH_TOKEN` env var (unset by default = current open behavior, matching HA Ingress already providing access control for add-on installs). When set, `main.py`'s `api_auth_middleware` requires credentials on **every** request — the static frontend bundle included — because guarding only `/api/*` would have required baking the token into the built JS bundle via a `VITE_API_TOKEN` build-time var, and an unauthenticated bundle means that token is trivially extractable by anyone who can reach the server. Accepts `Authorization: Basic <base64(anything:token)>` (username is ignored, only the password is checked) — the middleware returns `401` with `WWW-Authenticate: Basic realm="OwnFin"` when missing, so browsers show a native login prompt and then automatically re-attach credentials to every same-origin request, no frontend code required — or `Authorization: Bearer <token>` for scripts/non-browser clients. Both compared via `hmac.compare_digest` (constant-time). Exempts `/api/version` and `/api/banking/sync/callback` (must stay reachable by the bank's own redirect). Token read fresh per-request, not cached at import time. The earlier `VITE_API_TOKEN`/`frontend/.env`/`authHeaders()` frontend plumbing has been removed entirely — no longer needed.
- **Tests**: 195 backend (was 160) — new `test_security.py` (hash round-trip), `test_auth.py` (verify with hash + legacy-plaintext upgrade), `test_api_security.py` (CORS header absence, Basic + Bearer auth incl. exempt paths and static/root-path coverage), plus 2 new in `test_settings.py` (password survives an unrelated save, explicit clear still works).

### v2.8.7-beta — 2026-07-07 — Phase 0: Automated Bank Sync
- **New `bank_sync/` package**: `enable_banking.py` (PSD2 aggregator client, wraps `enablebanking_sdk`), `fints_client.py` (direct FinTS/HBCI client, wraps `fints`), `sync_runner.py` (`run_connection_sync`, `run_all_active_connections` — provider-agnostic orchestration).
- **New `bank_sync_connections` table**: tracks linked external accounts (owner, provider, institution_id, account_id_external, linked local `account_id`, status, last_synced_at, last_error). No credentials stored — Enable Banking uses an app private key (env var), FinTS uses a per-connection PIN (env var or per-request, never persisted). See "Automated Bank Sync" section below for full details.
- **New `bank_sync_pending_auth` table**: short-lived, correlates a PSD2 consent redirect's `state` back to the owner/institution that started it (the bank's redirect only echoes `code`+`state`, nothing else).
- **Shared ingestion pipeline**: `database.banking.ingest_bank_transaction_row()` extracted from the CSV import loop — now used by both CSV import and automated sync, so dedup (`imported_hash`) and auto-categorization (`bank_cat_rules`) behave identically regardless of source.
- **New router** `routers/bank_sync.py` at `/api/banking/sync/*`: `status`, `institutions`, `connect` (start PSD2 consent), `callback` (complete consent, redirects browser to `/?bank_sync=success|error`), `connect-fints`, `connections`, `{id}/run` (manual trigger), `DELETE {id}`.
- **New scheduler job** `daily_bank_sync` (scheduler.py) at sync_time+2min, between price sync and auto-checkin. Per-connection failures don't block others.
- **Frontend**: new `BankSyncSettings.jsx` component ("Connected accounts" group in SettingsSheet) — bank picker, connect/sync/remove per connection. `ImportGiroSheet` links to it ("Prefer automatic sync? Connect an account →").
- **Tests**: 160 backend (was 130) — new `tests/test_bank_sync.py` (30 tests): ingestion pipeline, provider mapping (Enable Banking + FinTS field mapping, verified against the actual installed SDK/library source), sync runner (dedup across runs, per-connection failure isolation), full router coverage including the pending-auth PSD2 flow.
- **Dependencies added**: `enablebanking_sdk`, `fints` in `requirements.txt`.
- **`.gitignore` hardened**: `*.pem`, `*.key`, `*.p12`, `*.pfx`, `.env.*` (except `.env.example`), `secrets/` — this feature introduces the first real secret material (private keys, PINs) the repo has to guard against.

### v2.8.6-beta — 2026-06-01
- **Historical cash tracking**: `broker_cash_history` table `(owner, broker, balance, date, UNIQUE(owner,broker,date))`; `upsert_broker_cash` inserts `INSERT OR IGNORE` snapshot per day; `get_broker_cash_history(conn, owner, days)` returns `[{date, total_balance}]`; `GET /api/portfolio/broker_cash/history`.
- **Test coverage expanded**: 130 tests (was 114) — new tests for sparplan PUT, execute→transaction, checkin isolation, checkin total invariant, configurable KeSt rate, `dividend_reinvested` exclusion, transactions limit, `update-sale-price`, and full broker_cash_history paths.

### v2.8.5-beta — 2026-06-01
- **Currency conversion via ISIN fix**: `_try_symbol(symbol, eur_ticker=None)` — new param; `fetch_price` passes original ticker as `eur_ticker` so `.L`/`.HK` currency conversion applies even when price is fetched via ISIN.
- **Ticker auto-heal**: `_heal_ticker(conn, pos, isin)` in `market.py` — when ISIN fallback succeeds and stored ticker is broken, queries OpenFIGI and updates `positions.ticker`. Called during `sync_all_positions`.
- **Gemeinsam monthly_income**: added `"monthly_income"` to the summed-fields list in `get_settings_gemeinsam()` (`database/planning.py`).
- **Budget surplus/deficit**: `remaining` → `budgetDelta = budgetBase - totalSpend` (unclamped); GiroHero shows "Übrig/Remaining: €X" (green) or "Überzogen/Over budget: €X" (red) below the stacked bar.
- **Cash override**: new `cash_override` setting (default 0) in `DEFAULT_SETTINGS`. Priority in `routers/portfolio.py`: `cash_override > 0` → broker_cash → `settings.cash`. UI: Settings → Giro & Household → "Cash balance (manual)".
- **Sync error summary**: new `GET /api/prices/sync-errors` returns `{count, positions}`. App.jsx fetches it on load and after each sync. SettingsSheet Price data section shows count + list when errors > 0.
- **In-progress badge**: GiroHero shows "LAUFEND / IN PROGRESS" chip when `monthOffset === 0` (current period).

### v2.8.2-beta — 2026-05-27
- **bucketOfDynamic fallback**: now falls back to `bucketOf(cat)` (static map) instead of hardcoding `'guilt'` — correct bucket for any unmatched category name.
- **Default categories seeded**: new `seed_default_categories_v1` migration runs `INSERT OR IGNORE` for all 23 `_DEFAULT_BANK_CATEGORIES` entries — existing DBs that only had 2 rows ("Sparen", "Investieren") now get the full list on next startup.
- **Phase date picker always enabled**: removed `disabled={!s.ref_month}`; `refMonth` falls back to current month so the picker is never grayed out.

### v2.7.0 — 2026-05-23
- **Transaction dedup by ISIN**: `transaction_exists()` now matches by `(ISIN, date, price×units)` instead of `(position_id, date, units, price)`. Robust across position re-creation. Falls back to position_id if no ISIN.
- **Configurable tax rate (Phase 4)**: `capital_gains_tax_rate` field in settings (default 0.275). `routers/realized_gains.py` reads it instead of hardcoded 27.5%.
- **Configurable scheduler (Phase 4)**: `scheduler_timezone` and `scheduler_sync_time` fields in settings (defaults: `Europe/Vienna`, `20:00`). `scheduler.py` reads these on startup.
- **Retired Siemens migrations**: `_migrate_siemens_position`, `_migrate_split_siemens_smp`, `_migrate_certificate_asset_class` are now no-ops. Migration IDs remain registered so they don't re-run.
- **Neutral defaults**: `DEFAULT_SETTINGS` contains no personal dates or amounts.

### v2.6.0 — 2026-05-23
- **Own accounts config (Phase 3)**: new `own_accounts` table `(id, iban, label)`. Replaces hardcoded `_OWN_POCKET_IBANS` constant entirely.
- **Transfer detection**: CSV import now queries `own_accounts` for IBAN matching; Pockets account-type detection unchanged.
- **`GET/POST /api/banking/own-accounts`**, **`DELETE /api/banking/own-accounts/{id}`**: full CRUD.
- **GiroTab settings modal**: new Own Accounts editor — list current IBANs, add by IBAN + label, delete by row.
- No hardcoded IBANs anywhere in source code.

### v2.5.0 — 2026-05-23
- **Configurable savings phases (Phase 2)**: new `phases` table `(owner, phase_index, name, duration_months, monthly_savings)`. Last phase has `duration_months=NULL` meaning "runs to goal".
- **Migration**: existing `sp0–sp3/ph0/ph1/ph3` settings rows auto-converted to phases on first run; no data loss.
- **`GET /api/settings`** now includes `phases` array. **`POST /api/phases?owner=X`** saves 1–4 phases; non-last phases must have positive `duration_months`.
- **`calculations.py`**: `savings_for_month(m, phases)`, `ph3_boundary(phases)`, `get_phase_annotations(phases)`, `calc_projection(settings, phases, start_value)` — no more hardcoded `sp0–sp3` keys.
- **`calculations.js`**: same refactor — `spForM`, `ph3Boundary`, `phaseAnnotations`, `calcProjMonthly` all take phases list. Phase boundary labels use user-defined names instead of hardcoded German strings.
- **SettingsSheet**: `sp0–sp3/ph0/ph1/ph3` sliders replaced with dynamic phases editor (add/remove phases, name + duration + savings per phase).
- **ProjektionTab**: scenario compare overrides `phases[0]/phases[1]` monthly savings; boundary lines use user-defined names.
- **`get_phases_gemeinsam()`**: sums `monthly_savings` per phase index across all aggregate members.
- **Tests**: 112 backend, 74 frontend.

### v2.3.1 — 2026-05-23
- **Transaction delete restored**: position sheet now has a dedicated "Transaktionen" tab showing all transactions with a delete button per row. Was silently dropped during the v2.1.0 design rework. Backend `DELETE /api/transactions/{id}` already existed.
- **`repository.yaml` added**: required by HA Supervisor for valid add-on repo recognition.
- **HA repo update mechanics**: version detection = `version` in `config.json` only (no releases/tags). HA polls every 3 hours. Dev branch trackable by adding repo URL with `#dev` suffix.
- **Auto port management**: `.githooks/` added — `post-checkout`/`post-merge` auto-set port (main=8000, other=8001); `pre-push` blocks wrong port. CI `check-port` job validates on every push. Activate once per clone: `git config core.hooksPath .githooks`.

### v2.3.0 — 2026-05-22
- **`database.py` → `database/` package**: `core.py` (migrations, init_db), `portfolio.py` (positions/prices/transactions), `planning.py` (settings/checkins), `banking.py`, `broker_cash.py`, `__init__.py` (re-exports). All callers unchanged. `conftest.py` patches `database.core.DB_PATH` directly.
- **No hardcoded default positions**: `_init_defaults` and `_migrate_new_positions` are no-ops. `DEFAULT_POSITIONS` removed. Fresh installs start empty — positions created via CSV import or manually. Existing DBs unaffected.
- `DEFAULT_SETTINGS.cash` = 0 for new installs.
- **ISIN → ticker auto-lookup** (`isin_lookup.py`): queries OpenFIGI API on new position creation (CSV import + manual POST). Prefers XETRA ("GY"), falls back to any known exchange. 5s timeout; returns `None` silently on failure.
- **CI**: Node.js 20 → 24 (actions/checkout@v5, setup-node@v5, setup-python@v6, node:24-alpine in Dockerfile). Docker build check now also runs on `dev` branch pushes.
- **Tests**: 108 backend tests (was 81). New: `test_settings.py` (15), `test_broker_cash.py` (8), banking categories/rules (18 new in `test_banking.py`).

### v2.2.0 — 2026-05-22
- **New `broker_cash` table**: `(owner, broker, balance, last_import, updated_at)` — PRIMARY KEY `(owner, broker)`. Stores cash balance per broker derived from CSV imports.
- **Broker cash derivation** (`importer.py`): `parse_cash_balance(bytes) → (float|None, str|None)` sums all EUR amounts from every row in a TR/Flatex CSV using `_CASH_AMOUNT_COLS` (`gesamtbetrag`, `buchungsbetrag`, `amount`, etc.). Sign is preserved — `_parse_num` strips sign, so detection happens before calling it.
- **`GET /api/portfolio/broker_cash`**: returns `{entries: [...], total: N}` per-broker breakdown.
- **`GET /api/portfolio/summary`** `cash_value` now: reads `broker_cash` total first, falls back to `settings.cash` if no broker cash imported yet. Fully backward compatible.
- **`POST /api/transactions/import`** response now includes `broker_cash: {broker, balance}`.
- **Migration cleanup**: `_migrate_fix_kauf_verkauf_bug` and `_migrate_fix_bitpanda_sells` are no-ops — their `_run_once` IDs remain registered so they won't re-run.
- **Tests**: 81 backend tests (was 77). 4 new in `test_transactions.py` covering CSV import + broker cash.

## Branch / Port Convention

| Branch | Port | Slug | Notes |
|---|---|---|---|
| `main` | **8000** | `ownfin` | Production — `config.json` maps `"8000/tcp": 8000` |
| `dev` / feature | **8001** | `ownfin_beta` | Dev/test — installs as a separate HA add-on alongside production |

**Port is managed automatically by git hooks — you do not need to change it manually.** Hooks in `.githooks/` auto-set the port on `post-checkout` and `post-merge`, and block pushes if the port doesn't match the target branch. CI also validates this.

One-time setup per clone (already done on the primary dev machine):
```
git config core.hooksPath .githooks
```

Do **not** use `environment.PORT` — HA Supervisor ignores the `environment` field in `config.json`.

## Git Workflow

**All changes must go through pull requests — no direct pushes to any branch (including `dev`).**

- Feature/fix branches are created from `dev`, PRed into `dev` for testing, then PRed into `main`
- **Every PR (including to `dev`) must include a version bump in `config.json` and a `CHANGELOG.md` entry** — so HA Supervisor picks up the new version on the beta add-on
- Every PR to `main` also requires the above (enforced by CI `check-release` job)
- Keep each PR to a single concern — do not mix branch-specific config changes (port, slug) with feature/fix changes

### Versioning scheme

| Target | Format | Example |
|---|---|---|
| `dev` / feature PRs | `X.Y.Z-beta` (patch bump + `-beta` suffix) | `2.8.2-beta`, `2.8.3-beta` |
| `main` PRs | `X.Y.Z` (clean semver, MINOR for features, PATCH for fixes) | `2.9.0`, `2.9.1` |

The `-beta` suffix signals a dev release; HA compares versions numerically on the base part so `2.8.2-beta > 2.8.1`. When a feature stream lands on main, the clean version (`2.9.0`) supersedes any `2.8.x-beta` dev builds.

## Architecture

**Backend**: FastAPI + SQLite3 (WAL mode), APScheduler, yfinance.

**Frontend**: React 18 + Vite, Chart.js + custom SVG charts (`SvgLineChart`, `SvgDonut`).

**Deployment**: Docker container / Home Assistant OS add-on.

## Key Business Rules

- **Cash is EXCLUDED from projections and plan calculations.** `portfolio_value()` in `calculations.py` handles depot positions only. Cash balance is tracked in the `broker_cash` table (auto-derived from TR/Flatex CSV imports) and falls back to `settings.cash` (manual). The portfolio summary `cash_value` field shows it separately.
- **Multi-user**: Multiple named users plus an aggregate "Gemeinsam" view. Most endpoints accept `?owner=<username>`.
- **Phase model**: 4 savings phases (ph0–ph3) with different monthly savings rates (sp0–sp3) and duration in months.
- **Auto-checkin**: APScheduler runs price sync at 20:00 Vienna, then auto-checkin at 20:05 (separate jobs since May 2026).

## Transaction Types

| type | units | price | effect |
|---|---|---|---|
| `buy` | positive | buy price/unit | adds units + increases cost basis |
| `sell` | negative | sell price/unit | reduces units; `sale_price` col auto-captures cost basis at time of sale |
| `dividend` | 0 | total amount € | record only; excluded from IRR |
| `dividend_reinvested` | 0 | total amount € | record only; excluded from IRR |

Realized gain = `(price - sale_price) * abs(units)`. KeSt = 27.5% on gains (Austria).

## Projection Chart (ProjektionTab)

- Uses `calcProjMonthly()` from `calculations.js` — monthly resolution with `{mo, total, paid}` data points.
- X-axis uses real calendar dates (short format: "Jan '26").
- Time range filter: Finanzziel / 1J / 2J / 5J / 10J / Max.
- "Ist (Check-in)" series overlaid from `checkins[].invested` mapped to month offsets.
- Chart start = `ref_month` (settings month 0). `baseline.start_value` is the invested-only start value.

## Giro / Banking

- **CSV format**: Tomorrow Bank — `account_type,booking_date,valuta_date,sender_or_recipient,iban,booking_type,description,category,amount,currency`
- **Amount parsing**: German format with non-breaking space (U+00A0) as thousands separator. `_parse_eur()` in `banking.py` handles all variants.
- **Auto-categorization**: `bank_cat_rules` table — keyword/field/match_type/category/priority. Applied on import; retroactive via `POST /api/banking/rules/apply`.
- **Deduplication**: `imported_hash` = SHA-256(date|amount_raw|description|iban).
- Case-insensitive bank name matching: frontend sends `bank=tomorrow` (lowercase), backend normalizes.

## Sparplans

- API returns `{sparplans: [...], monthly_total: N}` — NOT a bare array. Unwrap with `sparplans?.sparplans`.
- `position_id` must reference a real position in the DB.

## Scheduler Jobs

```
20:00 Europe/Vienna — daily_price_sync  (_sync_job)
20:02 Europe/Vienna — daily_bank_sync   (_bank_sync_job, runs before checkin so fresh transactions are included)
20:05 Europe/Vienna — daily_auto_checkin (_auto_checkin_job, skips if today's auto-checkin already exists)
```

## Automated Bank Sync

CSV import (`POST /api/banking/import`) always works with zero setup and remains the default. Automated sync is fully opt-in — nothing is configured out of the box, and the app functions identically without it.

**Why two providers, not one**: OwnFin can't talk to a bank's PSD2 API directly without becoming a licensed AISP itself — far beyond a personal project. Two different paths solve this for different bank types:

- **Enable Banking** (`bank_sync/enable_banking.py`) — a licensed PSD2 aggregator, used for neobanks like Tomorrow (built on Solarisbank) that don't expose their own FinTS interface. `enablebanking_sdk` wraps the JWT-signed REST API (RS256, app private key + app ID). Offers a genuinely free "Restricted Production" mode for accounts you link yourself — no paid tier needed for personal use. **Setup**: sign up at the Enable Banking Control Panel, register an application, download its private key (`<app_id>.pem`), then set in `.env` (see `.env.example`): `ENABLEBANKING_APP_ID`, `ENABLEBANKING_PRIVATE_KEY_PATH`, `ENABLEBANKING_REDIRECT_URL` (must point at `<your host>/api/banking/sync/callback`). Note: as of mid-2026, GoCardless Bank Account Data (the historically common free choice) stopped accepting new signups and Salt Edge dropped its free tier — Enable Banking is the current community-recommended alternative (Firefly III ships an integration against it too).
- **FinTS/HBCI** (`bank_sync/fints_client.py`) — genuinely self-hosted, zero third party, direct connection to the bank's own FinTS server. Works for traditional banks with a FinTS interface (DKB, Comdirect, most German/Austrian banks) — **not** Tomorrow. Wraps `python-fints`. **Setup**: register OwnFin as a FinTS client with Deutsche Kreditwirtschaft (one-time PDF form, ~2 week turnaround, no recurring cost) to get a product ID, then set `FINTS_PRODUCT_ID`. A PIN is required per bank login; for unattended scheduled sync set `FINTS_PIN_<connection_id>` in the environment — omit it and the connection just requires a manual sync (PIN passed transiently in the request body, never persisted).

**PSD2 consent isn't permanent**: the bank-login consent flow must be renewed periodically (~90 days is typical). A connection's `status` flips to `expired`/`error` when this happens; the UI surfaces it under Settings → Connected accounts.

**PSD2 redirect flow gotcha** (already handled, but worth understanding if touching this code): the bank's redirect after login only echoes back `code` and `state` query params — nothing else. `POST /connect` therefore persists `{state → owner, institution_name}` in `bank_sync_pending_auth` *before* redirecting, and `GET /callback` looks it up by `state` rather than trusting query params from the frontend. Don't "simplify" this by passing `owner`/`institution_name` as callback query params — a real bank redirect won't preserve them.

**Ingestion is shared with CSV import**: both paths call `database.ingest_bank_transaction_row()`, so dedup (`imported_hash`) and auto-categorization rules apply identically no matter how a transaction arrived.

**Never commit credentials**: `.env`, `*.pem`, `*.key` are git-ignored. FinTS PINs are never written to the database — only to environment variables (per-connection, via `FINTS_PIN_<id>`) or passed transiently in a manual-sync request body.

## API Security

- **No CORS by default.** `main.py` does not register `CORSMiddleware` unless `CORS_ALLOWED_ORIGIN` is explicitly set (to one exact origin — never a wildcard). The frontend is served same-origin in production and the Vite dev server proxies `/api` server-side, so cross-origin browser access was never actually needed; a wildcard here previously let any website read the full API response for a LAN-hosted instance. Don't re-add `allow_origins=["*"]`.
- **API auth is optional and off by default.** This app has no real session/login system — the per-owner "password" (`settings.password`) is a cosmetic UI lock, not request authentication, and HA add-on installs already get access control from HA Ingress. For standalone Docker deployments exposed beyond a trusted LAN, set `API_AUTH_TOKEN`. When set, `main.py::api_auth_middleware` requires credentials on **every** request — not just `/api/*`, the static frontend bundle too (exempts only `/api/version` and `/api/banking/sync/callback`). **Don't scope this back down to `/api/*` only** — that was the original design (issue #32) and it was broken: the frontend would need the token baked into its built JS bundle via a `VITE_API_TOKEN` build-time var to call its own API, and since the bundle itself would be unauthenticated, the token was trivially extractable by anyone who could reach the server (issue #40). Guarding everything sidesteps this: accepts `Authorization: Basic <base64(anything:token)>` — browsers show a native login prompt on the first `401` (`WWW-Authenticate: Basic` header) and then auto-attach credentials to every same-origin request afterward, no frontend code involved — or `Authorization: Bearer <token>` for scripts. Both compared via `hmac.compare_digest`.
- **Settings password is hashed** (`security.py`, stdlib `hashlib.scrypt`). `routers/settings.py::write_settings` hashes on set; `routers/auth.py::verify` checks the hash, with a legacy-plaintext fallback for pre-hashing installs that upgrades on next successful login. **Gotcha if you touch settings-saving code**: `GET /api/settings` strips `password` from its response, and `save_settings` replaces the entire JSON blob for that owner — so any settings save that doesn't explicitly include a `password` key would otherwise silently erase a previously-set password. `write_settings` guards against this by re-injecting the currently-stored password when the incoming payload omits the key entirely; only an explicit empty string clears it. Keep this guard if you refactor that endpoint.

## Testing

Run tests before and after any backend or logic change to catch regressions automatically.

**Backend** (195 tests):
```bash
pytest tests/ -q
```
- `tests/test_calculations.py` — 24 pure-math unit tests (projection, IRR, phase model)
- `tests/test_routers_portfolio.py` — 9 integration tests for `/api/portfolio/summary` and `/api/positions`
- `tests/test_banking.py` — 21 tests: `_parse_eur`, CSV import, dedup, categorization rules, categories CRUD, rules CRUD + retroactive apply
- `tests/test_bank_sync.py` — 30 tests: shared ingestion pipeline, Enable Banking/FinTS field mapping, sync runner (dedup, per-connection failure isolation), full `/api/banking/sync/*` router incl. PSD2 pending-auth flow — all provider calls mocked, no live credentials needed
- `tests/test_realized_gains.py` — 14 tests: KeSt 27.5% math, gain/loss split, dividend exclusion, by-year grouping, configurable rate
- `tests/test_sparplans.py` — 14 tests: response envelope shape, execute unit calculation, edit, 404 guards
- `tests/test_checkins.py` — 11 tests: upsert behavior, auto-checkin cash exclusion, Gemeinsam block, owner isolation
- `tests/test_transactions.py` — 11 tests: Gemeinsam guard, sell units sign enforcement, owner isolation, CSV import, broker cash
- `tests/test_settings.py` — 14 tests: GET shape, POST round-trip, Gemeinsam combined rates, shared date field sync, password survives unrelated saves
- `tests/test_broker_cash.py` — 14 tests: empty state, single entry, Gemeinsam aggregation, summary cash_value, historical cash tracking
- `tests/test_security.py` — 7 tests: password hash format, verify accept/reject, random salt, `is_hashed` legacy detection
- `tests/test_auth.py` — 11 tests: has-password, verify accept/reject, hashed storage, legacy-plaintext verify + opportunistic upgrade
- `tests/test_api_security.py` — 15 tests: no CORS header by default, optional `API_AUTH_TOKEN` covering every route (Basic + Bearer accept/reject, `WWW-Authenticate` challenge, exempt paths, static/root-path coverage)

**Frontend** (74 tests):
```bash
cd frontend && npm test
```
- `calculations.test.js` — `calcProjMonthly`, `calcProj`, `spForM`, `moOffset`, `phaseAnnotations`
- `utils.test.js` — formatting helpers
- `constants.test.js` — constants

**Test infrastructure**: Each test gets a fresh SQLite DB via `tmp_path`. FastAPI's `get_db` dependency is overridden; scheduler and `init_db` are patched to no-ops. Bank sync provider clients (`EnableBankingClient`, `FinTSClient`) are mocked via `unittest.mock.patch` at their import site (`routers.bank_sync.*` for router tests, `bank_sync.sync_runner.*` for runner tests) — no live external calls in CI.

**Coverage gaps** (no tests yet): UI behavior (component-level frontend tests).

## File Map

| File | Purpose |
|---|---|
| `database/` | DB package: `core.py` (migrations, init_db), `portfolio.py`, `planning.py`, `banking.py`, `broker_cash.py`, `bank_sync.py` (connections + pending-auth CRUD) |
| `bank_sync/` | Automated bank sync: `enable_banking.py`, `fints_client.py`, `sync_runner.py` (provider-agnostic orchestration) |
| `isin_lookup.py` | ISIN → Yahoo Finance ticker via OpenFIGI API |
| `security.py` | Settings-password hashing (`hash_password`/`verify_password`/`is_hashed`) |
| `calculations.py` | portfolio_value, IRR, projection |
| `scheduler.py` | APScheduler jobs (price sync, bank sync, auto-checkin) |
| `routers/portfolio.py` | Summary, history, performance, benchmark, monthly-review |
| `routers/banking.py` | Accounts, transactions, categories, budgets, rules, import |
| `routers/bank_sync.py` | `/api/banking/sync/*` — automated sync connect/callback/run/list/delete |
| `routers/transactions.py` | Portfolio transactions CRUD |
| `routers/realized_gains.py` | Realized G/V, KeSt calculation |
| `routers/sparplans.py` | Sparplan CRUD |
| `frontend/src/App.jsx` | Data loading, routing, user state |
| `frontend/src/tabs/UbersichtTab.jsx` | Dashboard (Hero, KPIs, chart, monthly review) |
| `frontend/src/tabs/PortfolioTab.jsx` | Portfolio views, realized gains, transaction form |
| `frontend/src/tabs/ProjektionTab.jsx` | Scenario chart, sparplan management, check-in history |
| `frontend/src/tabs/GiroTab.jsx` | Banking, rule editor, transaction feed |
| `frontend/src/components/BankSyncSettings.jsx` | "Connected accounts" panel — bank picker, connect/sync/remove |
| `frontend/src/calculations.js` | `calcProjMonthly`, `calcProj`, `moOffset`, helpers |
| `frontend/src/components/charts/SvgLineChart.jsx` | SVG line chart, supports `{x,y}` data points |
