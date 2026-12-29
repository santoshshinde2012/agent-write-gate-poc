"""Semantic Diff & Blast-Radius Gate comparing branch mutations against prod."""

from __future__ import annotations

import re

from agent_write_gate.db.connection import PostgresConnectionFactory
from agent_write_gate.domain.models import (
    BranchHandle,
    InvariantViolation,
    RowDiff,
    SemanticDiffReport,
)
from agent_write_gate.domain.policies import PolicyConfig

_DESTRUCTIVE_SQL_RE = re.compile(
    r"\b(DROP|TRUNCATE|ALTER|DELETE\s+FROM|GRANT|REVOKE)\b",
    re.IGNORECASE,
)

_TRACKED_COLS = (
    "region",
    "plan_tier",
    "monthly_fee_usd",
    "credit_balance_usd",
    "status",
    "outage_impacted",
)


class SemanticDiffGate:
    """Computes row-level diffs between prod and branch and enforces safety invariants."""

    def __init__(self, conn_factory: PostgresConnectionFactory) -> None:
        self._conn_factory = conn_factory

    def check_sql_safety(
        self, sql: str, policy: PolicyConfig
    ) -> list[InvariantViolation]:
        """Pre-execution static check for forbidden destructive SQL statements."""
        violations: list[InvariantViolation] = []
        if not policy.allow_destructive_sql and _DESTRUCTIVE_SQL_RE.search(sql):
            violations.append(
                InvariantViolation(
                    code="DESTRUCTIVE_SQL_FORBIDDEN",
                    severity="CRITICAL",
                    message="Destructive DDL/DML (DROP/TRUNCATE/ALTER/DELETE) is forbidden by policy.",
                    observed=sql.strip()[:120],
                    limit="allow_destructive_sql=False",
                )
            )
        return violations

    def analyze(
        self,
        branch: BranchHandle,
        sql: str,
        policy: PolicyConfig,
    ) -> SemanticDiffReport:
        violations = self.check_sql_safety(sql, policy)
        prod_rows = self._fetch_subscriptions(branch.source_db)
        branch_rows = self._fetch_subscriptions(branch.branch_name)

        row_diffs: list[RowDiff] = []
        total_credit_delta = 0.0
        affected_regions: set[str] = set()
        affected_tiers: set[str] = set()
        status_churn_count = 0

        all_keys = sorted(set(prod_rows.keys()) | set(branch_rows.keys()))
        for key in all_keys:
            before = prod_rows.get(key)
            after = branch_rows.get(key)

            if before is not None and after is None:
                row_diffs.append(
                    RowDiff(
                        table="subscriptions",
                        primary_key=key,
                        region=before["region"],
                        plan_tier=before["plan_tier"],
                        change_type="DELETE",
                        before=before,
                        after={},
                        credit_delta_usd=-float(before["credit_balance_usd"]),
                        monthly_fee_usd=float(before["monthly_fee_usd"]),
                    )
                )
                affected_regions.add(before["region"])
                affected_tiers.add(before["plan_tier"])
                continue

            if before is None and after is not None:
                delta = float(after["credit_balance_usd"])
                row_diffs.append(
                    RowDiff(
                        table="subscriptions",
                        primary_key=key,
                        region=after["region"],
                        plan_tier=after["plan_tier"],
                        change_type="INSERT",
                        before={},
                        after=after,
                        credit_delta_usd=round(delta, 2),
                        monthly_fee_usd=float(after["monthly_fee_usd"]),
                    )
                )
                total_credit_delta += delta
                affected_regions.add(after["region"])
                affected_tiers.add(after["plan_tier"])
                continue

            assert before is not None and after is not None
            changed = any(before[c] != after[c] for c in _TRACKED_COLS)
            if not changed:
                continue

            credit_delta = round(
                float(after["credit_balance_usd"])
                - float(before["credit_balance_usd"]),
                2,
            )
            total_credit_delta += credit_delta
            affected_regions.add(after["region"])
            affected_tiers.add(after["plan_tier"])
            if before["status"] != after["status"] and after["status"] in (
                "paused",
                "past_due",
            ):
                status_churn_count += 1

            row_diffs.append(
                RowDiff(
                    table="subscriptions",
                    primary_key=key,
                    region=after["region"],
                    plan_tier=after["plan_tier"],
                    change_type="UPDATE",
                    before=before,
                    after=after,
                    credit_delta_usd=credit_delta,
                    monthly_fee_usd=float(after["monthly_fee_usd"]),
                )
            )

        rows_touched = len(row_diffs)
        total_credit_delta = round(total_credit_delta, 2)
        sorted_regions = sorted(affected_regions)
        sorted_tiers = sorted(affected_tiers)

        if policy.require_non_empty_diff and rows_touched == 0:
            violations.append(
                InvariantViolation(
                    code="EMPTY_DIFF",
                    severity="WARNING",
                    message="Proposed SQL modified zero rows; no mutation to promote.",
                    observed=0,
                    limit=">= 1",
                )
            )

        if rows_touched > policy.max_rows_touched:
            violations.append(
                InvariantViolation(
                    code="MAX_ROWS_EXCEEDED",
                    severity="CRITICAL",
                    message=(
                        f"Blast radius exceeded: {rows_touched} rows touched "
                        f"(policy max {policy.max_rows_touched})."
                    ),
                    observed=rows_touched,
                    limit=policy.max_rows_touched,
                )
            )

        if abs(total_credit_delta) > policy.max_total_credit_delta_usd:
            violations.append(
                InvariantViolation(
                    code="MAX_CREDIT_DELTA_EXCEEDED",
                    severity="CRITICAL",
                    message=(
                        f"Total credit delta ${total_credit_delta:,.2f} exceeds "
                        f"policy cap ${policy.max_total_credit_delta_usd:,.2f}."
                    ),
                    observed=total_credit_delta,
                    limit=policy.max_total_credit_delta_usd,
                )
            )

        if policy.allowed_regions:
            disallowed = [r for r in sorted_regions if r not in policy.allowed_regions]
            if disallowed:
                violations.append(
                    InvariantViolation(
                        code="SCOPE_REGION_VIOLATION",
                        severity="CRITICAL",
                        message=(
                            f"Out-of-scope regions touched: {disallowed} "
                            f"(allowed: {policy.allowed_regions})."
                        ),
                        observed=sorted_regions,
                        limit=policy.allowed_regions,
                    )
                )

        over_fee = [
            d
            for d in row_diffs
            if d.credit_delta_usd
            > d.monthly_fee_usd * policy.max_credit_ratio_of_monthly_fee
        ]
        if over_fee:
            sample = over_fee[0]
            violations.append(
                InvariantViolation(
                    code="CREDIT_EXCEEDS_MONTHLY_FEE",
                    severity="CRITICAL",
                    message=(
                        f"{len(over_fee)} row(s) received credit exceeding monthly fee "
                        f"(e.g., {sample.primary_key}: +${sample.credit_delta_usd:.2f} vs "
                        f"${sample.monthly_fee_usd:.2f}/mo)."
                    ),
                    observed=sample.credit_delta_usd,
                    limit=round(
                        sample.monthly_fee_usd * policy.max_credit_ratio_of_monthly_fee,
                        2,
                    ),
                )
            )

        neg_bal = [
            d
            for d in row_diffs
            if d.after and float(d.after.get("credit_balance_usd", 0.0)) < 0.0
        ]
        if neg_bal:
            violations.append(
                InvariantViolation(
                    code="NEGATIVE_CREDIT_BALANCE",
                    severity="CRITICAL",
                    message=f"{len(neg_bal)} row(s) would end with a negative credit balance.",
                    observed=len(neg_bal),
                    limit=0,
                )
            )

        if not policy.allow_status_churn and status_churn_count > 3:
            violations.append(
                InvariantViolation(
                    code="BULK_STATUS_CHURN_FORBIDDEN",
                    severity="CRITICAL",
                    message=(
                        f"Bulk status pause/past_due affected {status_churn_count} rows "
                        f"(max 3 without override)."
                    ),
                    observed=status_churn_count,
                    limit=3,
                )
            )

        return SemanticDiffReport(
            branch_name=branch.branch_name,
            rows_touched=rows_touched,
            total_credit_delta_usd=total_credit_delta,
            affected_regions=sorted_regions,
            affected_tiers=sorted_tiers,
            row_diffs=row_diffs,
            violations=violations,
        )

    def _fetch_subscriptions(self, dbname: str) -> dict[str, dict]:
        with self._conn_factory.connect(dbname) as conn, conn.cursor() as cur:
            cur.execute(
                """
                    SELECT subscription_id, customer_id, region, plan_tier,
                           monthly_fee_usd::float AS monthly_fee_usd,
                           credit_balance_usd::float AS credit_balance_usd,
                           status, outage_impacted, row_version
                    FROM subscriptions
                    """
            )
            return {row["subscription_id"]: dict(row) for row in cur.fetchall()}
