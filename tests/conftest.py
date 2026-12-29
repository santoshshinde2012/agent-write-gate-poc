"""Pytest fixtures backed by live local PostgreSQL 17 and isolated temp Delta path."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent_write_gate.config import Settings
from agent_write_gate.db.connection import PostgresConnectionFactory
from agent_write_gate.services.agent_adapter import DeterministicBillingAgent
from agent_write_gate.services.audit_store import DeltaAuditStore
from agent_write_gate.services.branch_manager import PostgresBranchManager
from agent_write_gate.services.diff_gate import SemanticDiffGate
from agent_write_gate.services.merge_coordinator import MergeCoordinator
from agent_write_gate.services.seeder import DatabaseSeeder
from agent_write_gate.services.write_gate import WriteGateOrchestrator


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        delta_path=tmp_path / "delta_audit",
        results_path=tmp_path / "results.json",
    )


@pytest.fixture()
def conn_factory(settings: Settings) -> PostgresConnectionFactory:
    return PostgresConnectionFactory(settings)


@pytest.fixture(autouse=True)
def disposable_cluster(conn_factory, settings):
    """Tests reset tables. Check the Compose fixture or a named scratch cluster first."""
    if settings.pg_host not in {"127.0.0.1", "localhost"}:
        pytest.fail("Tests require a loopback PostgreSQL lab")
    expected = os.environ.get("ARTICLE_TEST_PGDATA")
    if not expected and (settings.pg_prod_db, settings.pg_user, settings.pg_port) != (
        "prod",
        "awg_admin",
        5433,
    ):
        pytest.fail(
            "Set ARTICLE_TEST_PGDATA to the disposable cluster's data directory"
        )
    with conn_factory.connect() as conn:
        actual = conn.execute("SHOW data_directory").fetchone()["data_directory"]
        if expected:
            if not Path(expected).samefile(actual):
                pytest.fail("Connected to an unexpected data directory")
        elif actual != "/var/lib/postgresql/data":
            pytest.fail("Expected the local Compose fixture")


@pytest.fixture()
def seeded_db(conn_factory: PostgresConnectionFactory):
    seeder = DatabaseSeeder(conn_factory)
    return seeder.reset_and_seed()


@pytest.fixture()
def gate(settings: Settings, conn_factory: PostgresConnectionFactory, seeded_db):
    return WriteGateOrchestrator(
        branch_manager=PostgresBranchManager(conn_factory),
        diff_gate=SemanticDiffGate(conn_factory),
        merge_coordinator=MergeCoordinator(conn_factory),
        audit_store=DeltaAuditStore(settings.delta_path),
        agent=DeterministicBillingAgent(),
    )
