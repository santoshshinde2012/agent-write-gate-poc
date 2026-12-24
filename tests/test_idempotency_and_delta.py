"""Tests for mid-commit crash rollback, idempotent replay, and Delta Lake audit parity."""

from __future__ import annotations

import pytest

from agent_write_gate.domain.models import ExecutionMode, GateOutcome
from agent_write_gate.experiments.scenarios import exp3_idempotent_replay_ticket
from agent_write_gate.services.audit_store import DeltaAuditStore
from agent_write_gate.services.merge_coordinator import SimulatedWorkerCrashError


def test_crash_rollback_and_idempotent_replay(gate, conn_factory, settings):
    ticket = exp3_idempotent_replay_ticket()

    with pytest.raises(SimulatedWorkerCrashError):
        gate.evaluate_and_execute(
            ticket,
            mode=ExecutionMode.APPLY,
            simulate_crash_before_commit=True,
        )

    with conn_factory.connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM credit_ledger WHERE decision_id = %s", (ticket.decision_id,))
            assert cur.fetchone()["cnt"] == 0

    first = gate.evaluate_and_execute(ticket, mode=ExecutionMode.APPLY)
    assert first.outcome == GateOutcome.APPLIED
    assert first.idempotent_replay is False

    second = gate.evaluate_and_execute(ticket, mode=ExecutionMode.APPLY)
    assert second.outcome == GateOutcome.ALREADY_APPLIED
    assert second.idempotent_replay is True

    with conn_factory.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(amount_usd), 0)::float AS total "
                "FROM credit_ledger WHERE decision_id = %s",
                (ticket.decision_id,),
            )
            row = cur.fetchone()
            assert row["cnt"] == 4
            assert abs(row["total"] - 140.0) < 0.01

    audit = DeltaAuditStore(settings.delta_path)
    assert audit.count_by_decision_id(ticket.decision_id) == 1
