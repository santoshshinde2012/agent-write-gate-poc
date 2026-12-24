"""FastAPI Write-Gate Engine serving branching, diffing, drift detection, and Delta audit APIs."""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from agent_write_gate.config import Settings, get_settings
from agent_write_gate.db.connection import PostgresConnectionFactory
from agent_write_gate.domain.models import ExecutionMode, Ticket
from agent_write_gate.domain.policies import PolicyConfig
from agent_write_gate.experiments.runner import ExperimentSuiteRunner
from agent_write_gate.services.agent_adapter import DeterministicBillingAgent, OllamaBillingAgent
from agent_write_gate.services.audit_store import DeltaAuditStore
from agent_write_gate.services.branch_manager import PostgresBranchManager
from agent_write_gate.services.diff_gate import SemanticDiffGate
from agent_write_gate.services.merge_coordinator import MergeCoordinator
from agent_write_gate.services.seeder import DatabaseSeeder
from agent_write_gate.services.write_gate import WriteGateOrchestrator


class GateEvaluateRequest(BaseModel):
    ticket: Ticket
    mode: ExecutionMode = ExecutionMode.DRY_RUN
    policy: PolicyConfig | None = None


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    conn_factory = PostgresConnectionFactory(cfg)
    seeder = DatabaseSeeder(conn_factory)
    branches = PostgresBranchManager(conn_factory)
    diff_gate = SemanticDiffGate(conn_factory)
    merger = MergeCoordinator(conn_factory)
    audit = DeltaAuditStore(cfg.delta_path)
    agent = (
        OllamaBillingAgent(cfg.ollama_url, cfg.ollama_model)
        if cfg.ollama_url
        else DeterministicBillingAgent()
    )
    gate = WriteGateOrchestrator(branches, diff_gate, merger, audit, agent)
    runner = ExperimentSuiteRunner(cfg)

    api = FastAPI(
        title="Agent Write Gate API",
        version="0.1.0",
        description="Copy-on-write Postgres branching, semantic diff gating, drift detection, and Delta Lake audit lineage.",
    )

    @api.get("/health")
    def health() -> dict[str, Any]:
        with conn_factory.connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                cur.fetchone()
        return {"status": "ok", "pg_port": cfg.pg_port, "prod_db": cfg.pg_prod_db}

    @api.post("/api/seed")
    def seed_database() -> dict[str, Any]:
        summary = seeder.reset_and_seed()
        return summary.__dict__

    @api.get("/api/stats")
    def stats() -> dict[str, Any]:
        with conn_factory.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        COUNT(*) AS total_subscriptions,
                        SUM(CASE WHEN outage_impacted THEN 1 ELSE 0 END) AS outage_impacted,
                        COALESCE(SUM(credit_balance_usd), 0)::float AS total_credits_usd
                    FROM subscriptions
                    """
                )
                sub_stats = dict(cur.fetchone())
                cur.execute("SELECT COUNT(*) AS cnt FROM credit_ledger")
                ledger_cnt = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) AS cnt FROM applied_decisions")
                applied_cnt = int(cur.fetchone()["cnt"])
        return {
            "postgres": {
                **sub_stats,
                "credit_ledger_rows": ledger_cnt,
                "applied_decisions": applied_cnt,
            },
            "delta_audit": audit.summary_stats(),
        }

    @api.get("/api/subscriptions")
    def list_subscriptions(
        region: str | None = Query(default=None),
        plan_tier: str | None = Query(default=None),
        outage_only: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if region:
            clauses.append("region = %s")
            params.append(region)
        if plan_tier:
            clauses.append("plan_tier = %s")
            params.append(plan_tier)
        if outage_only:
            clauses.append("outage_impacted = TRUE")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with conn_factory.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT subscription_id, customer_id, region, plan_tier,
                           monthly_fee_usd::float AS monthly_fee_usd,
                           credit_balance_usd::float AS credit_balance_usd,
                           status, outage_impacted, row_version
                    FROM subscriptions
                    {where}
                    ORDER BY subscription_id
                    LIMIT %s
                    """,
                    params,
                )
                return [dict(r) for r in cur.fetchall()]

    @api.post("/api/gate/evaluate")
    def evaluate_ticket(req: GateEvaluateRequest) -> dict[str, Any]:
        decision = gate.evaluate_and_execute(
            req.ticket,
            mode=req.mode,
            policy=req.policy,
        )
        return decision.model_dump(mode="json")

    @api.post("/api/experiments/run")
    def run_experiments() -> dict[str, Any]:
        return runner.run_all(reset_state=True)

    @api.get("/api/experiments/results")
    def get_experiment_results() -> dict[str, Any]:
        if not cfg.results_path.exists():
            raise HTTPException(
                status_code=404,
                detail="No experiment results found yet. POST /api/experiments/run first.",
            )
        return json.loads(cfg.results_path.read_text(encoding="utf-8"))

    @api.get("/api/audit")
    def query_audit(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
        return {
            "summary": audit.summary_stats(),
            "records": audit.query_recent(limit=limit),
        }

    return api


app = create_app()
