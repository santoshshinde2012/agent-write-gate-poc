"""Seed cohorts, status thresholds and the separate Delta commit boundary."""

import pytest

from agent_write_gate.domain.models import ExecutionMode, GateOutcome, Ticket
from agent_write_gate.experiments.scenarios import exp3_idempotent_replay_ticket


def test_actual_cohorts(seeded_db, conn_factory):
    with conn_factory.connect() as conn:
        groups = conn.execute("""
            SELECT region, count(*) AS accounts,
                   count(*) FILTER (WHERE plan_tier='Pro' AND outage_impacted) AS affected
            FROM subscriptions GROUP BY region
        """).fetchall()
    counts = {r["region"]: (r["accounts"], r["affected"]) for r in groups}
    assert counts == {
        "US": (134, 16),
        "EU": (121, 6),
        "APAC": (126, 12),
        "LATAM": (119, 8),
    }


@pytest.mark.parametrize("status", ["paused", "past_due"])
@pytest.mark.parametrize("rows", [3, 4])
def test_default_status_limit(gate, status, rows):
    ticket = Ticket(
        ticket_id="status-threshold",
        title="Synthetic status check",
        description="Check the first active EU subscriptions in a disposable branch",
        sql_override=(
            f"UPDATE subscriptions SET status='{status}' "
            f"WHERE subscription_id BETWEEN 'SUB-0001' AND 'SUB-{rows:04d}'"
        ),
    )
    result = gate.evaluate_and_execute(ticket, mode=ExecutionMode.SHADOW)
    assert result.diff_report.rows_touched == rows
    assert result.outcome == (
        GateOutcome.SHADOW_ALLOWED if rows == 3 else GateOutcome.SHADOW_BLOCKED
    )
    assert [v.code for v in result.diff_report.violations] == (
        [] if rows == 3 else ["BULK_STATUS_CHURN_FORBIDDEN"]
    )


def test_audit_failure_after_commit(gate, conn_factory, monkeypatch):
    ticket = exp3_idempotent_replay_ticket()

    def unavailable(record):
        assert record.decision_id == ticket.decision_id
        assert record.outcome == "applied"
        raise OSError("simulated append failure")

    def committed_state():
        with conn_factory.connect() as conn:
            return conn.execute(
                """
                SELECT COUNT(*) AS credits, SUM(amount_usd) AS amount,
                  (SELECT COUNT(*) FROM applied_decisions WHERE decision_id = %s) AS applied,
                  (SELECT COUNT(*) FROM mutation_audit WHERE decision_id = %s) AS audits
                FROM credit_ledger WHERE decision_id = %s
            """,
                (ticket.decision_id,) * 3,
            ).fetchone()

    with monkeypatch.context() as patch:
        patch.setattr(gate._audit, "append", unavailable)
        with pytest.raises(OSError, match="simulated append failure"):
            gate.evaluate_and_execute(ticket)
    before = committed_state()
    assert before == {"credits": 4, "amount": 140, "applied": 1, "audits": 1}
    assert gate._audit.count_by_decision_id(ticket.decision_id) == 0
    replay = gate.evaluate_and_execute(ticket)
    assert replay.outcome == GateOutcome.ALREADY_APPLIED
    assert committed_state() == before
    assert gate._audit.count_by_decision_id(ticket.decision_id) == 0
