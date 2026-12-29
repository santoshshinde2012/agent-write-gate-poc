# Agent Write Gate POC

A billing agent proposes SQL. The gate runs it on a PostgreSQL template copy, compares subscription rows with the live fixture and checks row versions before applying approved changes. The deterministic experiments use 500 synthetic subscriptions. They need no model API.

## Architecture

```mermaid
flowchart TD
    Ticket[Ticket and proposed SQL] --> Clone[Capture live versions and clone the database]
    Clone --> Screen{SQL screening}
    Screen -->|Pass| Run[Run SQL on the copy]
    Run --> Diff[Compare branch and live subscriptions]
    Diff --> Policy{Policy checks}
    Screen -->|Reject| Policy
    Policy -->|Shadow mode| Shadow[Record allow or block without applying]
    Policy -->|Apply mode, rejected| Block[Block by policy]
    Policy -->|Apply mode, passed| Check{Live row versions match}
    Check -->|No| Conflict[Block on drift]
    Check -->|Yes| Tx[PostgreSQL transaction keyed by decision_id]
    Tx -->|Already applied| Skip[Skip credit and Delta append]
    Tx -->|Exception before commit| Rollback[Roll back]
    Tx -->|New commit| Log[Separate Delta append]
    Block --> Log
    Conflict --> Log
    Shadow --> Log
    Log --> Read[DuckDB audit queries]
```

The branch uses `CREATE DATABASE ... TEMPLATE`, a database copy. The helper requires the source to be free of active clients and can terminate idle connections. Row versions are sampled before the copy. During apply, the coordinator locks the rows and checks their versions again. The SQL screen checks patterns. It does not sandbox arbitrary SQL.

## Run on a disposable local database

Use a fresh checkout with Python 3.12, uv and Docker Compose. The Compose service binds to loopback port 5433. The lab names its synthetic source database `prod`. **Seeding and tests reset its tables. The experiment command also clears the configured Delta directory.** Keep the defaults in a fresh checkout or use dedicated empty lab paths.

```sh
uv venv --python 3.12
uv pip install -e '.[dev]'
docker compose up -d --wait postgres
make test
make experiments
```

For a separate native test cluster, set `AWG_PG_HOST=127.0.0.1`, the `AWG_PG_PORT`, `AWG_PG_USER`, `AWG_PG_PASSWORD`, `AWG_PG_DB` and `AWG_PG_ADMIN_DB` values, plus `ARTICLE_TEST_PGDATA` pointing to the local data directory. Pytest checks the directory before resetting tables. The lab role needs to create and drop database copies. Set `AWG_DELTA_PATH` and `AWG_RESULTS_PATH` to fresh locations.

Run `make api` and `make ui` in separate terminals to inspect the results at [the review console](http://127.0.0.1:8501). Keep both services local. Stop them before `docker compose down`. The Compose volume persists until explicitly removed.

## What the four experiments check

| Experiment | Result in the synthetic fixture |
|---|---|
| Missing region predicate | The ticket targets six EU accounts. The copy changes 42 accounts by $2,100. Limits on row count, net credit and region block the write. |
| Live balance changes | After cloning, a synchronous callback uses a second connection to add $10 to each of three live accounts. The branch then proposes $300 across six rows. The net difference is $270. Policy allows it, but three stale versions block the merge. |
| Rollback and replay | An exception before commit leaves no credits. A new attempt writes four APAC Starter credits totaling $140. Replaying the same decision ID adds nothing. This run has one PostgreSQL mutation audit and one Delta entry for the applied decision. |
| Shadow evaluation | The gate allows 14 safe tickets and blocks 11 hazards in a fixed set of 25. No shadow decisions are applied. |

On a fresh run, the separate Delta log contains 28 events at version 27. One apply, one policy block and one drift block account for three of them. The remaining 25 are shadow decisions. This is an application append log. The reset helper can remove it.

### Boundaries covered by the tests

- The default limits are 15 rows and $1,000 in absolute net credit change. The EU restriction comes from this ticket. The default policy leaves the region unrestricted.
- Three changes to `paused` or `past_due` pass the default status rule. Four trigger a block.
- Replay checks the decision ID. It does not compare a new request fingerprint.
- If the Delta append fails after commit, the four credits, decision and mutation audit remain in PostgreSQL. Replay skips the append as well. [The boundary test](tests/test_article_boundaries.py) verifies the missing Delta entry.

## Recorded dashboard views

The captures show one PostgreSQL 17 run. Branch timings depend on the machine and load. A fresh run may have different labels and timings.

### 1. Experiment Scorecard & 25-Ticket Shadow-Mode Burn-In
![Experiment Scorecard and Shadow Burn-In](docs/images/01-experiment-scorecard-shadow-burn-in.png)

### 2. Semantic Diff & Blast-Radius Gate Inspector (Experiment 1)
![Semantic Diff and Blast-Radius Gate](docs/images/02-semantic-diff-blast-radius-gate.png)

### 3. Concurrent Production Drift & Idempotent Replay (Experiments 2 & 3)
![Concurrent Production Drift and Idempotent Replay](docs/images/03-concurrent-drift-and-idempotent-replay.png)

### 4. Delta Lake Audit Explorer Queried via DuckDB
![Delta Lake Audit Explorer](docs/images/04-delta-lake-audit-explorer.png)

---

## API Reference (FastAPI on Port `8101`)

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/health` | Verify Postgres 17 connectivity |
| `GET` | `/api/stats` | Live Postgres + Delta Lake audit summary |
| `GET` | `/api/subscriptions` | Query seeded accounts by region, tier, or outage flag |
| `POST` | `/api/seed` | Reset and re-seed all 500 deterministic accounts |
| `POST` | `/api/gate/evaluate` | Run any ticket through branching, semantic diff, drift check, and optional apply |
| `POST` | `/api/experiments/run` | Execute all 4 experiments end to end |
| `GET` | `/api/experiments/results` | Retrieve structured JSON metrics from the latest run |
| `GET` | `/api/audit` | Query local Delta Lake audit records via DuckDB |
