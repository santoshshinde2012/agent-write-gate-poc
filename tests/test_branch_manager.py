"""Tests for PostgresBranchManager (CREATE DATABASE ... TEMPLATE prod)."""

from __future__ import annotations

from agent_write_gate.services.branch_manager import PostgresBranchManager


def test_create_execute_and_drop_branch(conn_factory, seeded_db):
    bm = PostgresBranchManager(conn_factory)
    branch = bm.create_branch("unit_test_01")
    try:
        assert branch.branch_name.startswith("branch_unit_test_01")
        assert branch.creation_ms >= 0.0
        assert len(branch.base_versions) == 500

        affected = bm.execute_on_branch(
            branch,
            "UPDATE subscriptions SET credit_balance_usd = 50.00 WHERE region = 'EU' AND plan_tier = 'Pro' AND outage_impacted = TRUE;",
        )
        assert affected == 6

        with (
            conn_factory.connect() as conn,
            conn.cursor() as cur,
        ):
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM subscriptions WHERE credit_balance_usd > 0"
            )
            assert cur.fetchone()["cnt"] == 0
    finally:
        bm.drop_branch(branch)
