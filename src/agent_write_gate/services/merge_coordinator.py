"""Concurrent production drift detector and idempotent transactional merge coordinator."""

from __future__ import annotations

import hashlib
import json
import uuid

from agent_write_gate.db.connection import PostgresConnectionFactory
from agent_write_gate.domain.models import (
    BranchHandle,
    DriftConflict,
    SemanticDiffReport,
    Ticket,
)


class SimulatedWorkerCrashError(RuntimeError):
    """Raised intentionally in Experiment 3 to prove atomic rollback and idempotent replay."""


class MergeCoordinator:
    """Detects concurrent prod row_version drift and applies approved diffs idempotently."""

    def __init__(self, conn_factory: PostgresConnectionFactory) -> None:
        self._conn_factory = conn_factory

    def detect_drift(
        self,
        branch: BranchHandle,
        diff_report: SemanticDiffReport,
    ) -> list[DriftConflict]:
        """Compares base row_version at branch creation against live prod row_version."""
        touched_ids = [d.primary_key for d in diff_report.row_diffs]
        if not touched_ids:
            return []

        diff_by_id = {d.primary_key: d for d in diff_report.row_diffs}
        conflicts: list[DriftConflict] = []

        with self._conn_factory.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT subscription_id, region, row_version,
                           credit_balance_usd::float AS credit_balance_usd,
                           status
                    FROM subscriptions
                    WHERE subscription_id = ANY(%s)
                    """,
                    (touched_ids,),
                )
                prod_rows = {row["subscription_id"]: row for row in cur.fetchall()}

        for sub_id in touched_ids:
            base_ver = branch.base_versions.get(sub_id, 1)
            prod_row = prod_rows.get(sub_id)
            if prod_row is None:
                continue
            curr_ver = int(prod_row["row_version"])
            if curr_ver != base_ver:
                d = diff_by_id[sub_id]
                conflicts.append(
                    DriftConflict(
                        subscription_id=sub_id,
                        region=prod_row["region"],
                        base_version=base_ver,
                        current_prod_version=curr_ver,
                        prod_credit_balance_usd=float(prod_row["credit_balance_usd"]),
                        branch_credit_balance_usd=float(
                            d.after.get("credit_balance_usd", 0.0)
                        ),
                        prod_status=str(prod_row["status"]),
                        branch_status=str(d.after.get("status", "")),
                    )
                )
        return conflicts

    def apply_idempotently(
        self,
        decision_id: str,
        ticket: Ticket,
        branch: BranchHandle,
        diff_report: SemanticDiffReport,
        *,
        simulate_crash_before_commit: bool = False,
    ) -> tuple[str, bool]:
        """Applies verified row diffs in one Postgres transaction keyed by decision_id.

        Returns (outcome_code, was_idempotent_replay).
        """
        payload_hash = self._hash_diff(diff_report)
        touched_ids = [d.primary_key for d in diff_report.row_diffs]

        with self._conn_factory.connect() as conn:
            try:
                with conn.cursor() as cur:
                    # 1. Idempotency check
                    cur.execute(
                        "SELECT status FROM applied_decisions WHERE decision_id = %s",
                        (decision_id,),
                    )
                    existing = cur.fetchone()
                    if existing is not None and existing["status"] == "applied":
                        return ("already_applied", True)

                    # 2. Row-level lock + TOCTOU version re-check
                    cur.execute(
                        """
                        SELECT subscription_id, row_version
                        FROM subscriptions
                        WHERE subscription_id = ANY(%s)
                        FOR UPDATE
                        """,
                        (touched_ids,),
                    )
                    locked = {row["subscription_id"]: int(row["row_version"]) for row in cur.fetchall()}
                    for sub_id in touched_ids:
                        if locked.get(sub_id) != branch.base_versions.get(sub_id):
                            conn.rollback()
                            return ("blocked_drift", False)

                    # 3. Apply row mutations + append credit_ledger entries
                    for diff in diff_report.row_diffs:
                        if diff.change_type == "UPDATE":
                            after = diff.after
                            cur.execute(
                                """
                                UPDATE subscriptions
                                SET plan_tier = %s,
                                    monthly_fee_usd = %s,
                                    credit_balance_usd = %s,
                                    status = %s,
                                    outage_impacted = %s,
                                    row_version = row_version + 1,
                                    updated_at = NOW()
                                WHERE subscription_id = %s
                                """,
                                (
                                    after["plan_tier"],
                                    after["monthly_fee_usd"],
                                    after["credit_balance_usd"],
                                    after["status"],
                                    after["outage_impacted"],
                                    diff.primary_key,
                                ),
                            )
                            if diff.credit_delta_usd != 0.0:
                                cur.execute(
                                    """
                                    INSERT INTO credit_ledger (
                                        credit_id, subscription_id, decision_id,
                                        ticket_id, amount_usd, reason
                                    )
                                    VALUES (%s, %s, %s, %s, %s, %s)
                                    """,
                                    (
                                        f"CRD-{uuid.uuid4().hex[:12]}",
                                        diff.primary_key,
                                        decision_id,
                                        ticket.ticket_id,
                                        diff.credit_delta_usd,
                                        ticket.title,
                                    ),
                                )

                    # 4. Record idempotency key and relational audit row
                    cur.execute(
                        """
                        INSERT INTO applied_decisions (
                            decision_id, ticket_id, branch_name, status,
                            rows_affected, total_credit_delta_usd, payload_hash
                        )
                        VALUES (%s, %s, %s, 'applied', %s, %s, %s)
                        """,
                        (
                            decision_id,
                            ticket.ticket_id,
                            branch.branch_name,
                            diff_report.rows_touched,
                            diff_report.total_credit_delta_usd,
                            payload_hash,
                        ),
                    )
                    cur.execute(
                        """
                        INSERT INTO mutation_audit (
                            audit_id, decision_id, ticket_id, mode, outcome,
                            rows_touched, credit_delta_usd, drift_conflicts, policy_violations
                        )
                        VALUES (%s, %s, %s, 'apply', 'applied', %s, %s, 0, 0)
                        """,
                        (
                            f"AUD-{uuid.uuid4().hex[:12]}",
                            decision_id,
                            ticket.ticket_id,
                            diff_report.rows_touched,
                            diff_report.total_credit_delta_usd,
                        ),
                    )

                    # 5. Optional crash injection right before commit (Exp 3)
                    if simulate_crash_before_commit:
                        raise SimulatedWorkerCrashError(
                            "Simulated worker crash mid-commit before transaction finalization."
                        )

                conn.commit()
                return ("applied", False)
            except Exception:
                conn.rollback()
                raise

    def _hash_diff(self, diff_report: SemanticDiffReport) -> str:
        canonical = json.dumps(
            [
                {
                    "pk": d.primary_key,
                    "type": d.change_type,
                    "delta": d.credit_delta_usd,
                    "after_status": d.after.get("status"),
                    "after_tier": d.after.get("plan_tier"),
                }
                for d in diff_report.row_diffs
            ],
            sort_keys=True,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
