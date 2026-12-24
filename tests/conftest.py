"""Pytest fixtures backed by live local PostgreSQL 17 and isolated temp Delta path."""

from __future__ import annotations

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
