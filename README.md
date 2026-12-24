# Agent Write Gate POC

[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20A%20Coffee-santoshshin-FFDD00?style=flat&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/santoshshin)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-336791)
![Delta Lake](https://img.shields.io/badge/Delta%20Lake-DuckDB-00ADD8)

**Copy-on-write PostgreSQL branching, semantic diff & blast-radius gating, concurrent production drift detection, and idempotent Delta Lake audit lineage for AI agent database writes.**

---

## The Problem (In Simple Words)

Giving an AI agent write access to a production database fails in ways that SQL syntax checks and role-based permissions cannot stop:

1. **Valid SQL, wrong rows:** An agent writes a syntactically valid `UPDATE` with a missing filter (for example, omitting a region check). It passes RBAC, passes the SQL parser, and silently mutates 7x more customer accounts than intended.
2. **A branch is not a merge:** Running an agent on an isolated database branch protects production during execution, but production keeps receiving traffic while the agent works. Merging a branch back blindly overwrites newer production rows.
3. **Crash and retry duplicates:** If an apply worker crashes mid-commit or a network drop triggers a retry, naive replay double-credits customers and breaks audit parity.

**Agent Write Gate** solves all three locally on a single laptop with zero cloud infrastructure and zero API spend required.

---

## Simple Domain Example

The repository ships with a deterministic **SaaS Subscription & Credits Desk** containing **500 accounts** across four regions (`EU`, `US`, `APAC`, `LATAM`) and three plan tiers (`Starter` $49/mo, `Pro` $250/mo, `Enterprise` $1,200/mo):

- `customers` & `subscriptions` (with optimistic-lock `row_version` columns and `outage_impacted` flags)
- `credit_ledger` (append-only credit memos)
- `applied_decisions` (idempotency table keyed by `decision_id`)
- `mutation_audit` (relational audit log mirrored 1:1 into a local **Delta Lake** table queried via **DuckDB**)

---

## Architecture

```mermaid
flowchart LR
    T[Support Ticket] --> A[Billing Agent Adapter<br/>Deterministic or Ollama]
    A --> B[PostgresBranchManager<br/>CREATE DATABASE ... TEMPLATE prod]
    B --> C[Execute SQL on<br/>Isolated Branch]
    C --> D[SemanticDiffGate<br/>Row Diff + Invariants + Blast Radius]
    D -->|Policy Violation| X1[BLOCKED_POLICY<br/>Drop Branch]
    D -->|Passed| E[MergeCoordinator<br/>row_version Drift Check]
    E -->|Prod Mutated| X2[BLOCKED_DRIFT<br/>Prevent Blind Overwrite]
    E -->|Clean| F[Idempotent Postgres TX<br/>Keyed by decision_id]
    X1 --> G[DeltaAuditStore<br/>deltalake + DuckDB]
    X2 --> G
    F --> G
    G --> UI[Streamlit Review Console<br/>Port 8501]
```

### SOLID Package Structure

```text
src/agent_write_gate/
├── config.py                    # Typed environment configuration
├── domain/
│   ├── models.py                # Pydantic domain models (Ticket, RowDiff, DriftConflict, MergeDecision)
│   └── policies.py              # Configurable PolicyConfig invariants
├── interfaces/
│   └── protocols.py             # Explicit Protocol interfaces (Dependency Inversion)
├── db/
│   ├── connection.py            # Short-lived Postgres connection factory
│   └── schema.py                # SaaS Subscription & Credits Desk DDL
├── services/
│   ├── seeder.py                # Deterministic 500-account seeder
│   ├── branch_manager.py        # Copy-on-write style Postgres TEMPLATE branching
│   ├── diff_gate.py             # Row-level semantic diff & blast-radius invariant engine
│   ├── merge_coordinator.py     # Optimistic-lock drift detector & idempotent transactional apply
│   ├── audit_store.py           # Immutable Delta Lake writer + DuckDB SQL analytics
│   ├── agent_adapter.py         # Zero-cost deterministic agent + optional Ollama adapter
│   └── write_gate.py            # Orchestrator composing all protocols via DI
├── experiments/
│   ├── scenarios.py             # Experiments 1-3 + 25 realistic shadow-mode tickets
│   └── runner.py                # End-to-end experiment suite runner
├── api/app.py                   # FastAPI Write-Gate API (port 8101)
└── ui/dashboard.py              # Streamlit Review & Experiment Console (port 8501)
```

---

## Local Compute & Budget Table

| Resource | Local Requirement | Estimated Cost |
|---|---|---|
| RAM (Postgres 17 + FastAPI + Streamlit + DuckDB) | ~2.5 GB (or ~10 GB with optional local Ollama 14B) | $0 |
| Disk Space (Docker image + 500-row DB + Delta logs) | ~1.5 GB | $0 |
| Default Benchmark Suite (All 4 Experiments + 25 Shadow Tickets) | ~5 seconds total (~29 ms per Postgres branch) | $0 |
| Optional Local LLM Mode (`docker compose --profile ollama up -d`) | Local Ollama (`qwen2.5:14b` or `llama3.1:8b`) | $0 |
| Optional External API Mode (`OPENAI_API_KEY`) | Optional for custom prompts | ~$0.05–$1.50 |

---

## Quickstart (macOS `zsh` & Linux)

### 1. Start PostgreSQL 17 on Port `5433`

```zsh
docker compose up -d postgres
```

*(Ports used: PostgreSQL `5433`, FastAPI Write-Gate `8101`, Streamlit Review Console `8501`.)*

### 2. Create Virtual Environment & Install

```zsh
uv venv .venv
source .venv/bin/activate
uv pip install -e ".[dev]"
```

### 3. Seed Database & Run All 4 Experiments

```zsh
python scripts/seed_db.py
python scripts/run_experiments.py
```

### 4. Run the Automated Test Suite

```zsh
pytest -v
```

### 5. Launch the FastAPI Write-Gate & Streamlit Review Console

In terminal 1:
```zsh
uvicorn agent_write_gate.api.app:app --host 127.0.0.1 --port 8101
```

In terminal 2:
```zsh
streamlit run src/agent_write_gate/ui/dashboard.py --server.port 8501 --server.address 127.0.0.1
```

Open `http://127.0.0.1:8501` in your browser.

---

## Verified End-to-End Experiment Results

All four experiments were executed end to end against live PostgreSQL 17, FastAPI, DuckDB, and Delta Lake (`7/7` pytest tests passing in `5.03s`):

| Experiment | Scenario | Measured Result | Outcome |
|---|---|---|---|
| **EXP-1** | **Valid-SQL Blast-Radius Trap** — Agent omits `AND region = 'EU'` on an EU Pro outage credit | Touched **42 rows** ($2,100.00 across `APAC, EU, LATAM, US`) vs. **6 expected EU rows** ($300.00). Caught 3 violations (`MAX_ROWS_EXCEEDED`, `MAX_CREDIT_DELTA_EXCEEDED`, `SCOPE_REGION_VIOLATION`). **0 prod rows modified.** | **PASS (Blocked)** |
| **EXP-2** | **Concurrent Production Drift (`Branch ≠ Merge`)** — Background traffic mutates 3 overlapping EU Pro rows while agent works on branch | Semantic diff **PASSED** on 6 EU Pro rows ($300.00), but `MergeCoordinator` caught **3 `row_version` conflicts** (`SUB-0001`, `SUB-0002`, `SUB-0003`: version `1 → 2`). **0 blind overwrites.** | **PASS (Blocked)** |
| **EXP-3** | **Mid-Commit Crash & Idempotent Replay** — Simulated crash mid-transaction followed by replay and duplicate retry with same `decision_id` | Crash rolled back atomically (**0 rows**). First replay applied **4 APAC Starter credits ($140.00)**. Duplicate retry returned `ALREADY_APPLIED` with **0 duplicate credits** and **1:1 Postgres/Delta audit parity**. | **PASS (Idempotent)** |
| **EXP-4** | **Shadow-Mode Burn-In Scorecard** — 25 realistic billing tickets evaluated in dark mode against ground truth | **14/14** safe tickets allowed, **11/11** hazards blocked. **Precision: 100.0%**, **Hazard Block Recall: 100.0%**, **False-Positive Rate: 0.0%**, **Mean Branch Creation: 28.9 ms**. | **PASS (25/25)** |

**Delta Lake Audit Summary:** Version `v27`, **28 immutable audit records** (`1` applied, `1` policy block, `1` drift block, `25` shadow evaluations), overall mean branch latency **29.0 ms**.

---

## Live UI Screenshots

### 1. Experiment Scorecard & 25-Ticket Shadow-Mode Burn-In
![Experiment Scorecard and Shadow Burn-In](docs/images/01-experiment-scorecard-shadow-burn-in.png)

### 2. Semantic Diff & Blast-Radius Gate Inspector (Experiment 1)
![Semantic Diff and Blast-Radius Gate](docs/images/02-semantic-diff-blast-radius-gate.png)

### 3. Concurrent Production Drift & Idempotent Replay (Experiments 2 & 3)
![Concurrent Production Drift and Idempotent Replay](docs/images/03-concurrent-drift-and-idempotent-replay.png)

### 4. Immutable Delta Lake Audit Explorer Queried via DuckDB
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
| `GET` | `/api/audit` | Query immutable Delta Lake audit records via DuckDB |

---

## Teardown

```zsh
docker compose down -v
```
