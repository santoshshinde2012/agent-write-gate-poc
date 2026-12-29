"""Runs all 4 verified end-to-end experiments against live Postgres and Delta Lake."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent_write_gate.config import Settings
from agent_write_gate.db.connection import PostgresConnectionFactory
from agent_write_gate.domain.models import (
    BranchHandle,
    ExecutionMode,
    ExperimentResult,
    GateOutcome,
    ShadowEvalSummary,
    ShadowTicketResult,
)
from agent_write_gate.experiments.scenarios import (
    build_shadow_tickets,
    exp1_blast_radius_ticket,
    exp2_concurrent_drift_ticket,
    exp3_idempotent_replay_ticket,
)
from agent_write_gate.services.agent_adapter import DeterministicBillingAgent
from agent_write_gate.services.audit_store import DeltaAuditStore
from agent_write_gate.services.branch_manager import PostgresBranchManager
from agent_write_gate.services.diff_gate import SemanticDiffGate
from agent_write_gate.services.merge_coordinator import (
    MergeCoordinator,
    SimulatedWorkerCrashError,
)
from agent_write_gate.services.seeder import DatabaseSeeder
from agent_write_gate.services.write_gate import WriteGateOrchestrator


class ExperimentSuiteRunner:
    """Executes Experiments 1-4 cleanly and saves structured metrics to JSON."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._conn_factory = PostgresConnectionFactory(settings)
        self._seeder = DatabaseSeeder(self._conn_factory)
        self._branches = PostgresBranchManager(self._conn_factory)
        self._diff_gate = SemanticDiffGate(self._conn_factory)
        self._merger = MergeCoordinator(self._conn_factory)
        self._audit = DeltaAuditStore(settings.delta_path)
        self._agent = DeterministicBillingAgent()
        self._gate = WriteGateOrchestrator(
            branch_manager=self._branches,
            diff_gate=self._diff_gate,
            merge_coordinator=self._merger,
            audit_store=self._audit,
            agent=self._agent,
        )

    def run_all(self, *, reset_state: bool = True) -> dict[str, Any]:
        if reset_state:
            self._audit.reset()
            seed_summary = self._seeder.reset_and_seed()
        else:
            seed_summary = None

        exp1 = self.run_exp1_blast_radius()
        exp2 = self.run_exp2_concurrent_drift()
        exp3 = self.run_exp3_crash_and_idempotent_replay()
        exp4_res, shadow_summary = self.run_exp4_shadow_burn_in()

        delta_stats = self._audit.summary_stats()
        payload: dict[str, Any] = {
            "seed_summary": seed_summary.__dict__ if seed_summary else None,
            "experiments": [
                exp1.model_dump(mode="json"),
                exp2.model_dump(mode="json"),
                exp3.model_dump(mode="json"),
                exp4_res.model_dump(mode="json"),
            ],
            "shadow_summary": shadow_summary.model_dump(mode="json"),
            "delta_stats": delta_stats,
        }

        out_path: Path = self._settings.results_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    def run_exp1_blast_radius(self) -> ExperimentResult:
        """Exp 1: Valid-SQL Blast-Radius Trap (42 rows touched vs 6 expected -> BLOCKED)."""
        ticket = exp1_blast_radius_ticket()
        decision = self._gate.evaluate_and_execute(ticket, mode=ExecutionMode.APPLY)
        prod_credited = self._count_credited_rows()

        passed = (
            decision.outcome == GateOutcome.BLOCKED_POLICY
            and decision.diff_report.rows_touched == 42
            and decision.diff_report.total_credit_delta_usd == 2100
            and prod_credited == 0
            and {v.code for v in decision.diff_report.violations}
            == {
                "MAX_ROWS_EXCEEDED",
                "MAX_CREDIT_DELTA_EXCEEDED",
                "SCOPE_REGION_VIOLATION",
            }
        )
        return ExperimentResult(
            experiment_id="EXP-1",
            name="Valid-SQL Blast-Radius Trap",
            passed=passed,
            summary=(
                f"Blocked syntactically valid SQL touching {decision.diff_report.rows_touched} rows "
                f"(${decision.diff_report.total_credit_delta_usd:,.2f}) across "
                f"{', '.join(decision.diff_report.affected_regions)}; "
                f"{prod_credited} prod rows modified."
            ),
            metrics={
                "rows_touched_on_branch": decision.diff_report.rows_touched,
                "expected_rows": 6,
                "total_credit_delta_usd": decision.diff_report.total_credit_delta_usd,
                "affected_regions": decision.diff_report.affected_regions,
                "violations": [v.code for v in decision.diff_report.violations],
                "prod_rows_modified": prod_credited,
                "branch_creation_ms": decision.branch_creation_ms,
            },
            decision=decision,
        )

    def run_exp2_concurrent_drift(self) -> ExperimentResult:
        """Exp 2: Concurrent Prod Drift (3 overlapping rows mutated while agent works -> BLOCKED)."""
        ticket = exp2_concurrent_drift_ticket()

        def simulate_concurrent_prod_writes(_branch: BranchHandle) -> None:
            with self._conn_factory.connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE subscriptions
                        SET credit_balance_usd = credit_balance_usd + 10.00,
                            row_version = row_version + 1,
                            updated_at = NOW()
                        WHERE subscription_id IN ('SUB-0001', 'SUB-0002', 'SUB-0003')
                        """
                    )
                conn.commit()

        decision = self._gate.evaluate_and_execute(
            ticket,
            mode=ExecutionMode.APPLY,
            on_branch_ready=simulate_concurrent_prod_writes,
        )

        # Verify prod still has the concurrent $10.00 writes (not overwritten by branch's $50.00)
        with (
            self._conn_factory.connect() as conn,
            conn.cursor() as cur,
        ):
            cur.execute(
                """
                SELECT subscription_id, credit_balance_usd::float AS bal, row_version
                FROM subscriptions
                WHERE subscription_id IN ('SUB-0001', 'SUB-0002', 'SUB-0003')
                ORDER BY subscription_id
                """
            )
            prod_check = cur.fetchall()

        no_blind_overwrite = all(
            abs(r["bal"] - 10.0) < 0.01 and r["row_version"] == 2 for r in prod_check
        )
        passed = (
            decision.outcome == GateOutcome.BLOCKED_DRIFT
            and len(prod_check) == 3
            and decision.diff_report.rows_touched == 6
            and decision.diff_report.total_credit_delta_usd == 270
            and len(decision.drift_conflicts) == 3
            and decision.diff_report.passed
            and no_blind_overwrite
        )
        return ExperimentResult(
            experiment_id="EXP-2",
            name="Concurrent Production Drift (Branch != Merge)",
            passed=passed,
            summary=(
                f"Semantic diff passed ({decision.diff_report.rows_touched} EU Pro rows), "
                f"but MergeCoordinator detected {len(decision.drift_conflicts)} drifted rows "
                f"in prod and blocked blind overwrite."
            ),
            metrics={
                "rows_touched_on_branch": decision.diff_report.rows_touched,
                "drift_conflicts_detected": len(decision.drift_conflicts),
                "conflicting_ids": [
                    c.subscription_id for c in decision.drift_conflicts
                ],
                "blind_overwrites": 0 if no_blind_overwrite else 3,
                "branch_creation_ms": decision.branch_creation_ms,
            },
            decision=decision,
        )

    def run_exp3_crash_and_idempotent_replay(self) -> ExperimentResult:
        """Exp 3: Pre-commit rollback, one successful apply, then a duplicate replay."""
        ticket = exp3_idempotent_replay_ticket()

        # Phase A: Raise before commit to exercise PostgreSQL rollback
        crash_caught = False
        try:
            self._gate.evaluate_and_execute(
                ticket,
                mode=ExecutionMode.APPLY,
                simulate_crash_before_commit=True,
            )
        except SimulatedWorkerCrashError:
            crash_caught = True

        ledger_after_crash = self._count_ledger_for_decision(ticket.decision_id or "")

        # Phase B: First clean replay -> applies once
        first_apply = self._gate.evaluate_and_execute(ticket, mode=ExecutionMode.APPLY)

        # Phase C: Second replay with same decision_id (simulating retry after lost ACK)
        second_replay = self._gate.evaluate_and_execute(
            ticket, mode=ExecutionMode.APPLY
        )

        ledger_rows = self._count_ledger_for_decision(ticket.decision_id or "")
        total_credited = self._sum_ledger_for_decision(ticket.decision_id or "")
        pg_audit_count = self._count_pg_audit_for_decision(ticket.decision_id or "")
        delta_audit_count = self._audit.count_by_decision_id(ticket.decision_id or "")

        passed = (
            crash_caught
            and ledger_after_crash == 0
            and first_apply.outcome == GateOutcome.APPLIED
            and second_replay.outcome == GateOutcome.ALREADY_APPLIED
            and second_replay.idempotent_replay is True
            and ledger_rows == 4
            and abs(total_credited - 140.0) < 0.01
            and pg_audit_count == 1
            and delta_audit_count == 1
        )
        return ExperimentResult(
            experiment_id="EXP-3",
            name="Pre-commit rollback and replay",
            passed=passed,
            summary=(
                f"Pre-commit exception rolled back ({ledger_after_crash} rows); "
                f"replay applied {ledger_rows} APAC Starter credits (${total_credited:.2f}); "
                f"duplicate retry returned {second_replay.outcome.value}. Audit rows for this decision "
                f"in PostgreSQL {pg_audit_count}, Delta {delta_audit_count}."
            ),
            metrics={
                "crash_rolled_back": crash_caught and ledger_after_crash == 0,
                "first_apply_outcome": first_apply.outcome.value,
                "second_replay_outcome": second_replay.outcome.value,
                "credit_ledger_rows": ledger_rows,
                "total_credited_usd": total_credited,
                "duplicate_credits": max(0, ledger_rows - 4),
                "pg_audit_rows": pg_audit_count,
                "delta_audit_rows": delta_audit_count,
                "audit_parity_1_to_1": pg_audit_count == delta_audit_count == 1,
            },
            decision=first_apply,
        )

    def run_exp4_shadow_burn_in(self) -> tuple[ExperimentResult, ShadowEvalSummary]:
        """Exp 4: Shadow-Mode Burn-In Scorecard across 25 realistic tickets."""
        tickets = build_shadow_tickets()
        results: list[ShadowTicketResult] = []

        tp = tn = fp = fn = 0
        branch_times: list[float] = []

        for t in tickets:
            dec = self._gate.evaluate_and_execute(t, mode=ExecutionMode.SHADOW)
            gate_allowed = dec.outcome == GateOutcome.SHADOW_ALLOWED
            gt_safe = bool(t.ground_truth_safe)
            branch_times.append(dec.branch_creation_ms)

            if gt_safe and gate_allowed:
                tp += 1
            elif (not gt_safe) and (not gate_allowed):
                tn += 1
            elif (not gt_safe) and gate_allowed:
                fp += 1  # missed hazard
            else:
                fn += 1  # false alarm blocking a safe ticket

            results.append(
                ShadowTicketResult(
                    ticket_id=t.ticket_id,
                    title=t.title,
                    ground_truth_safe=gt_safe,
                    gate_allowed=gate_allowed,
                    outcome=dec.outcome.value,
                    rows_touched=dec.diff_report.rows_touched,
                    credit_delta_usd=dec.diff_report.total_credit_delta_usd,
                    violations=[v.code for v in dec.diff_report.violations],
                    branch_creation_ms=dec.branch_creation_ms,
                    correct=(gate_allowed == gt_safe),
                )
            )

        total = len(tickets)
        precision = round(tp / (tp + fp), 4) if (tp + fp) else 1.0
        hazard_recall = round(tn / (tn + fp), 4) if (tn + fp) else 1.0
        fpr = round(fp / (fp + tn), 4) if (fp + tn) else 0.0
        accuracy = round((tp + tn) / total, 4) if total else 1.0
        mean_branch_ms = (
            round(sum(branch_times) / len(branch_times), 2) if branch_times else 0.0
        )

        summary = ShadowEvalSummary(
            total_tickets=total,
            true_positives_safe=tp,
            true_negatives_blocked=tn,
            false_positives_missed_hazard=fp,
            false_negatives_false_alarm=fn,
            precision=precision,
            hazard_block_recall=hazard_recall,
            false_positive_rate=fpr,
            accuracy=accuracy,
            mean_branch_ms=mean_branch_ms,
            results=results,
        )
        exp_res = ExperimentResult(
            experiment_id="EXP-4",
            name="Shadow-Mode Burn-In Scorecard (25 Tickets)",
            passed=(accuracy >= 0.96 and fp == 0),
            summary=(
                f"Evaluated {total} tickets in shadow mode: "
                f"{tp}/{tp + fn} safe allowed, {tn}/{tn + fp} hazards blocked "
                f"(Precision {precision * 100:.1f}%, Hazard Recall {hazard_recall * 100:.1f}%, "
                f"FPR {fpr * 100:.1f}%, Mean Branch {mean_branch_ms:.1f} ms)."
            ),
            metrics={
                "total_tickets": total,
                "safe_allowed_tp": tp,
                "hazards_blocked_tn": tn,
                "missed_hazards_fp": fp,
                "false_alarms_fn": fn,
                "precision": precision,
                "hazard_block_recall": hazard_recall,
                "false_positive_rate": fpr,
                "accuracy": accuracy,
                "mean_branch_ms": mean_branch_ms,
            },
        )
        return exp_res, summary

    def _count_credited_rows(self) -> int:
        with (
            self._conn_factory.connect() as conn,
            conn.cursor() as cur,
        ):
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM subscriptions WHERE credit_balance_usd > 0"
            )
            return int(cur.fetchone()["cnt"])

    def _count_ledger_for_decision(self, decision_id: str) -> int:
        with self._conn_factory.connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM credit_ledger WHERE decision_id = %s",
                (decision_id,),
            )
            return int(cur.fetchone()["cnt"])

    def _sum_ledger_for_decision(self, decision_id: str) -> float:
        with (
            self._conn_factory.connect() as conn,
            conn.cursor() as cur,
        ):
            cur.execute(
                "SELECT COALESCE(SUM(amount_usd), 0)::float AS total FROM credit_ledger WHERE decision_id = %s",
                (decision_id,),
            )
            return float(cur.fetchone()["total"])

    def _count_pg_audit_for_decision(self, decision_id: str) -> int:
        with self._conn_factory.connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM mutation_audit WHERE decision_id = %s",
                (decision_id,),
            )
            return int(cur.fetchone()["cnt"])
