# AGENTS.md

Guidelines and domain invariants for AI agents working in `crypto-tracker`. See `README.md` for architecture and setup instructions, and `SEQUENCE_DIAGRAM.md` for full data-flow diagrams.

## Project Context

`crypto-tracker` is a personal crypto tax-lot and FIFO cost-basis tracker:
- **Ingest**: `import_binance_csv/` (Binance.US tax CSVs) and `coinbase/` (Coinbase Advanced Trade API / JSON fills) normalize fills into MariaDB `transactions` (`Source` = `'binanceus'` or `'coinbase'`).
- **Process**: `processor/` derives buy lots (`positions`) and sell events (`sales`) from `transactions`, then links them via FIFO matching in `position_sales`.
- **Serve & View**: `api/` (Flask on `:5000`) queries MariaDB; `app/` (React 18 + `@tanstack/react-query` + `react-data-table-component` on `:3000`) displays open positions and annual sales/gains.

## Domain & Correctness Invariants

1. **Financial Arithmetic (`Decimal` Only)**
   - Always use Python `decimal.Decimal` (parsed from strings, never `float(...)`) for crypto quantities, USD prices, fees, proceeds, and cost basis.
   - MariaDB stores quantities as `DECIMAL(65,9)` and USD values/prices as `DECIMAL(65,6)`. Never lower `decimal.getcontext().prec` below what those scales require (default `28`+ significant digits is safe; `prec = 10` truncates real quantities).
   - Serialize `Decimal` values as strings in JSON API responses (`api/src/helpers.py`) to avoid IEEE-754 precision loss in JavaScript.

2. **Deterministic FIFO Lot Ordering**
   - Every query or in-memory sort that selects buy lots (`positions`) or sell events (`sales`) for FIFO matching **must** enforce explicit chronological ordering with a deterministic tie-breaker: `ORDER BY Order_Date ASC, Id ASC`. Never rely on implicit primary-key/insertion scan order, since exchanges and historical backfills can be imported out of order.
   - Keep `transactions` as the immutable source of truth; derived state (`positions`, `sales`, `position_sales`) should be deterministically reproducible from `transactions`.

3. **SQL Safety & MariaDB Timestamp Rules**
   - Always use parameterized `%s` / `%(name)s` placeholders with `mysql-connector-python`—never string concatenation.
   - Never subtract MariaDB `TIMESTAMP` columns directly (`MAX(Time) - MIN(Time)` subtracts `YYYYMMDDHHMMSS` integers, not seconds). Always use `TIMESTAMPDIFF(SECOND, MIN(Time), MAX(Time))`.
   - Keep `Category` filters consistent across `get_coins()`, `insert-positions.py`, and `insert-sales.py` (e.g., `Spot Trading` and `Basic Trading`).
   - Ensure schema changes in `mysql/init/` succeed on a **brand-new empty data volume** (`docker-entrypoint-initdb.d` executes `0-init.sql`, `1-alter-tables.sql`, etc. in lexical order).

4. **Frontend Date Handling (Tax-Year Accuracy)**
   - Never pass date-only ISO strings (`'YYYY-MM-DD'`) directly to `new Date(str)` in JavaScript—it parses as UTC midnight and shifts dates back one calendar day (and across tax years on Jan 1) in US timezones. Parse or format `YYYY-MM-DD` components directly, and guard against `null` dates (unmatched sales) so they do not render as Unix epoch (`12/31/1969`).

## Operational & Repo Gotchas

- **Two MariaDB data directories exist**:
  - `./start-mariadb.sh` mounts `data/crypto-taxes/` on network `crypto-tracker_default` with container hostname `crypto-tracker-db`.
  - `docker-compose.yml` mounts `data/crypto-tracker-db/` on network `db-network` with service hostname `db`.
  - Be explicit about which path you are testing against so data does not appear "missing".
- **`.env` placement**:
  - `.env-dev` is the committed template. `start-api.sh` and `start-coinbase.sh` read root `.env` via `--env-file .env`, whereas `import_binance_csv/src/` and `processor/src/` read `.env` from their mounted working directory via `python-decouple`.
- **`.gitignore` ignores `*.csv` and `*.json` globally**:
  - This protects personal tax exports (`import_binance_csv/files/`, `coinbase/src/files/`). Never commit personal fill CSVs/JSONs, `.env` files, or `data/`.
  - If you legitimately add or check a project `.json` file (such as `app/package.json`), note that `*.json` is matched by `.gitignore`.

## Verification & GitHub Workflow

- **Python**: When adding or modifying FIFO/aggregation logic, keep pure calculation functions decoupled from MySQL cursors and verify them with `pytest` unit tests covering multi-lot partial fills, exact lot closure, out-of-order imports, year boundaries, and uncovered sales.
- **React (`app/`)**: Run `CI=true npm test` and `npm run build` inside `app/` to verify UI changes.
- **GitHub CLI**: Use `gh` with `-R jisleyjr/crypto-tracker` for issues and pull requests.
