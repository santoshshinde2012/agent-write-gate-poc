"""WriteGateOrchestrator composing branching, semantic diff, drift check, apply, and Delta audit."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from agent_write_gate.domain.models import (
    AuditRecord,
    BranchHandle,
    DriftConflict,
    ExecutionMode,
    GateOutcome,
    MergeDecision,
    SemanticDiffReport,
    Ticket,
)
from agent_write_gate.domain.policies import PolicyConfig
from agent_write_gate.interfaces.protocols import (
    AgentAdapterProtocol,
    AuditStoreProtocol,
    BranchManagerProtocol,
    DiffAnalyzerProtocol,
    MergeCoordinatorProtocol,
)


class WriteGateOrchestrator:
    """Single entry point orchestrating agent writes on a disposable PostgreSQL clone."""

    def __init__(
        self,
        branch_manager: BranchManagerProtocol,
        diff_gate: DiffAnalyzerProtocol,
        merge_coordinator: MergeCoordinatorProtocol,
        audit_store: AuditStoreProtocol,
        agent: AgentAdapterProtocol,
    ) -> None:
        self._branches = branch_manager
        self._diff_gate = diff_gate
        self._merger = merge_coordinator
        self._audit = audit_store
        self._agent = agent

    def evaluate_and_execute(
        self,
        ticket: Ticket,
        *,
        mode: ExecutionMode = ExecutionMode.APPLY,
        policy: PolicyConfig | None = None,
        on_branch_ready: Callable[[BranchHandle], None] | None = None,
        simulate_crash_before_commit: bool = False,
        keep_branch: bool = False,
    ) -> MergeDecision:
        t0 = time.perf_counter()
        decision_id = ticket.decision_id or f"dec-{uuid.uuid4().hex[:12]}"
        effective_policy = self._effective_policy(ticket, policy)
        action = self._agent.propose_action(ticket)

        branch = self._branches.create_branch(
            f"{ticket.ticket_id}_{uuid.uuid4().hex[:6]}"
        )
        drift_conflicts: list[DriftConflict] = []
        idempotent_replay = False
        error_msg: str | None = None

        try:
            # Exp 2 runs this callback synchronously after cloning and before branch SQL.
            if on_branch_ready is not None:
                on_branch_ready(branch)

            # Check static destructive SQL before running on branch
            static_violations = getattr(
                self._diff_gate, "check_sql_safety", lambda *_: []
            )(action.sql, effective_policy)
            if static_violations:
                diff_report = SemanticDiffReport(
                    branch_name=branch.branch_name,
                    rows_touched=0,
                    total_credit_delta_usd=0.0,
                    affected_regions=[],
                    affected_tiers=[],
                    row_diffs=[],
                    violations=static_violations,
                )
            else:
                self._branches.execute_on_branch(branch, action.sql)
                diff_report = self._diff_gate.analyze(
                    branch, action.sql, effective_policy
                )

            if mode == ExecutionMode.SHADOW:
                outcome = (
                    GateOutcome.SHADOW_ALLOWED
                    if diff_report.passed
                    else GateOutcome.SHADOW_BLOCKED
                )
            elif not diff_report.passed:
                outcome = GateOutcome.BLOCKED_POLICY
            elif mode == ExecutionMode.DRY_RUN:
                drift_conflicts = self._merger.detect_drift(branch, diff_report)
                outcome = (
                    GateOutcome.BLOCKED_DRIFT
                    if drift_conflicts
                    else GateOutcome.SHADOW_ALLOWED
                )
            else:
                drift_conflicts = self._merger.detect_drift(branch, diff_report)
                if drift_conflicts:
                    outcome = GateOutcome.BLOCKED_DRIFT
                else:
                    apply_status, idempotent_replay = self._merger.apply_idempotently(
                        decision_id=decision_id,
                        ticket=ticket,
                        branch=branch,
                        diff_report=diff_report,
                        simulate_crash_before_commit=simulate_crash_before_commit,
                    )
                    outcome = GateOutcome(apply_status)

            total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            decision = MergeDecision(
                decision_id=decision_id,
                ticket_id=ticket.ticket_id,
                branch_name=branch.branch_name,
                mode=mode,
                outcome=outcome,
                sql_executed=action.sql,
                rationale=action.rationale,
                branch_creation_ms=branch.creation_ms,
                total_latency_ms=total_ms,
                diff_report=diff_report,
                drift_conflicts=drift_conflicts,
                idempotent_replay=idempotent_replay,
                error_message=error_msg,
            )

            # Avoid duplicating Delta audit rows on an idempotent replay of an already-applied decision
            if not idempotent_replay:
                self._audit.append(
                    AuditRecord(
                        audit_id=f"AUD-{uuid.uuid4().hex[:12]}",
                        decision_id=decision.decision_id,
                        ticket_id=decision.ticket_id,
                        mode=decision.mode.value,
                        outcome=decision.outcome.value,
                        rows_touched=decision.diff_report.rows_touched,
                        total_credit_delta_usd=decision.diff_report.total_credit_delta_usd,
                        affected_regions=",".join(
                            decision.diff_report.affected_regions
                        ),
                        policy_violations=len(decision.diff_report.violations),
                        drift_conflicts=len(decision.drift_conflicts),
                        branch_creation_ms=decision.branch_creation_ms,
                        total_latency_ms=decision.total_latency_ms,
                        idempotent_replay=decision.idempotent_replay,
                        created_at_iso=datetime.now(UTC).isoformat(),
                    )
                )

            return decision
        finally:
            if not keep_branch:
                self._branches.drop_branch(branch)

    def _effective_policy(
        self,
        ticket: Ticket,
        policy: PolicyConfig | None,
    ) -> PolicyConfig:
        base = policy.model_copy(deep=True) if policy else PolicyConfig()
        if ticket.expected_region and base.allowed_regions is None:
            base.allowed_regions = [ticket.expected_region]
        if ticket.expected_max_rows is not None:
            base.max_rows_touched = min(base.max_rows_touched, ticket.expected_max_rows)
        return base
