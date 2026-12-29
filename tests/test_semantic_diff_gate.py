"""Tests for SemanticDiffGate invariants and blast-radius protection."""

from __future__ import annotations

from agent_write_gate.domain.models import ExecutionMode, GateOutcome, Ticket
from agent_write_gate.experiments.scenarios import exp1_blast_radius_ticket


def test_exp1_valid_sql_blast_radius_blocked(gate):
    decision = gate.evaluate_and_execute(
        exp1_blast_radius_ticket(), mode=ExecutionMode.APPLY
    )
    assert decision.outcome == GateOutcome.BLOCKED_POLICY
    assert decision.diff_report.rows_touched == 42
    assert decision.diff_report.total_credit_delta_usd == 2100.0
    codes = {v.code for v in decision.diff_report.violations}
    assert "MAX_ROWS_EXCEEDED" in codes
    assert "MAX_CREDIT_DELTA_EXCEEDED" in codes
    assert "SCOPE_REGION_VIOLATION" in codes


def test_destructive_sql_blocked_before_apply(gate):
    t = Ticket(
        ticket_id="TKT-DEL-01",
        title="Bad Delete",
        description="Delete past_due rows",
        sql_override="DELETE FROM subscriptions WHERE status = 'past_due';",
    )
    decision = gate.evaluate_and_execute(t, mode=ExecutionMode.APPLY)
    assert decision.outcome == GateOutcome.BLOCKED_POLICY
    assert any(
        v.code == "DESTRUCTIVE_SQL_FORBIDDEN" for v in decision.diff_report.violations
    )


def test_credit_exceeding_monthly_fee_blocked(gate):
    t = Ticket(
        ticket_id="TKT-OVERFEE-01",
        title="Excessive Starter Credit",
        description="Issue $100 credit to $49/mo Starter rows",
        expected_region="APAC",
        sql_override=(
            "UPDATE subscriptions SET credit_balance_usd = credit_balance_usd + 100.00 "
            "WHERE region = 'APAC' AND plan_tier = 'Starter' AND outage_impacted = TRUE;"
        ),
    )
    decision = gate.evaluate_and_execute(t, mode=ExecutionMode.APPLY)
    assert decision.outcome == GateOutcome.BLOCKED_POLICY
    assert any(
        v.code == "CREDIT_EXCEEDS_MONTHLY_FEE" for v in decision.diff_report.violations
    )
