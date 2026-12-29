"""Tests for concurrent production drift detection (Branch != Merge)."""

from __future__ import annotations

from agent_write_gate.domain.models import BranchHandle, ExecutionMode, GateOutcome
from agent_write_gate.experiments.scenarios import exp2_concurrent_drift_ticket


def test_concurrent_prod_drift_blocks_blind_overwrite(gate, conn_factory):
    def mutate_prod(_branch: BranchHandle) -> None:
        with conn_factory.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE subscriptions
                    SET credit_balance_usd = 10.00, row_version = row_version + 1
                    WHERE subscription_id IN ('SUB-0001', 'SUB-0002', 'SUB-0003')
                    """
                )
            conn.commit()

    decision = gate.evaluate_and_execute(
        exp2_concurrent_drift_ticket(),
        mode=ExecutionMode.APPLY,
        on_branch_ready=mutate_prod,
    )
    assert decision.diff_report.passed is True
    assert decision.outcome == GateOutcome.BLOCKED_DRIFT
    assert len(decision.drift_conflicts) == 3
    assert {c.subscription_id for c in decision.drift_conflicts} == {
        "SUB-0001",
        "SUB-0002",
        "SUB-0003",
    }
