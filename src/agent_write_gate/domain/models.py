"""Core domain models for Agent Write Gate."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class ExecutionMode(str, Enum):
    APPLY = "apply"
    SHADOW = "shadow"
    DRY_RUN = "dry_run"


class GateOutcome(str, Enum):
    APPLIED = "applied"
    ALREADY_APPLIED = "already_applied"
    BLOCKED_POLICY = "blocked_policy"
    BLOCKED_DRIFT = "blocked_drift"
    SHADOW_ALLOWED = "shadow_allowed"
    SHADOW_BLOCKED = "shadow_blocked"
    FAILED_EXECUTION = "failed_execution"


class Ticket(BaseModel):
    ticket_id: str
    title: str
    description: str
    requested_by: str = "support_desk"
    expected_region: str | None = None
    expected_plan_tier: str | None = None
    expected_max_rows: int | None = None
    decision_id: str | None = None
    sql_override: str | None = None
    ground_truth_safe: bool | None = None


class ProposedAction(BaseModel):
    ticket_id: str
    agent_name: str
    sql: str
    rationale: str


class BranchHandle(BaseModel):
    branch_name: str
    source_db: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    creation_ms: float
    base_versions: dict[str, int] = Field(default_factory=dict)


class RowDiff(BaseModel):
    table: str
    primary_key: str
    region: str
    plan_tier: str
    change_type: str  # "UPDATE" | "INSERT" | "DELETE"
    before: dict[str, Any] = Field(default_factory=dict)
    after: dict[str, Any] = Field(default_factory=dict)
    credit_delta_usd: float = 0.0
    monthly_fee_usd: float = 0.0


class InvariantViolation(BaseModel):
    code: str
    severity: str = "CRITICAL"
    message: str
    observed: Any = None
    limit: Any = None


class SemanticDiffReport(BaseModel):
    branch_name: str
    rows_touched: int
    total_credit_delta_usd: float
    affected_regions: list[str]
    affected_tiers: list[str]
    row_diffs: list[RowDiff] = Field(default_factory=list)
    violations: list[InvariantViolation] = Field(default_factory=list)

    @property
    def passed(self) -> bool:
        return len(self.violations) == 0


class DriftConflict(BaseModel):
    subscription_id: str
    region: str
    base_version: int
    current_prod_version: int
    prod_credit_balance_usd: float
    branch_credit_balance_usd: float
    prod_status: str
    branch_status: str


class MergeDecision(BaseModel):
    decision_id: str
    ticket_id: str
    branch_name: str
    mode: ExecutionMode
    outcome: GateOutcome
    sql_executed: str
    rationale: str
    branch_creation_ms: float
    total_latency_ms: float
    diff_report: SemanticDiffReport
    drift_conflicts: list[DriftConflict] = Field(default_factory=list)
    idempotent_replay: bool = False
    error_message: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuditRecord(BaseModel):
    audit_id: str
    decision_id: str
    ticket_id: str
    mode: str
    outcome: str
    rows_touched: int
    total_credit_delta_usd: float
    affected_regions: str
    policy_violations: int
    drift_conflicts: int
    branch_creation_ms: float
    total_latency_ms: float
    idempotent_replay: bool
    created_at_iso: str


class ShadowTicketResult(BaseModel):
    ticket_id: str
    title: str
    ground_truth_safe: bool
    gate_allowed: bool
    outcome: str
    rows_touched: int
    credit_delta_usd: float
    violations: list[str]
    branch_creation_ms: float
    correct: bool


class ShadowEvalSummary(BaseModel):
    total_tickets: int
    true_positives_safe: int
    true_negatives_blocked: int
    false_positives_missed_hazard: int
    false_negatives_false_alarm: int
    precision: float
    hazard_block_recall: float
    false_positive_rate: float
    accuracy: float
    mean_branch_ms: float
    results: list[ShadowTicketResult]


class ExperimentResult(BaseModel):
    experiment_id: str
    name: str
    passed: bool
    summary: str
    metrics: dict[str, Any] = Field(default_factory=dict)
    decision: MergeDecision | None = None
