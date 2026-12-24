"""Explicit Protocol interfaces supporting Dependency Inversion (SOLID)."""

from __future__ import annotations

from typing import Any, Protocol

from agent_write_gate.domain.models import (
    AuditRecord,
    BranchHandle,
    DriftConflict,
    ProposedAction,
    SemanticDiffReport,
    Ticket,
)
from agent_write_gate.domain.policies import PolicyConfig


class BranchManagerProtocol(Protocol):
    def create_branch(self, run_id: str) -> BranchHandle: ...
    def execute_on_branch(self, branch: BranchHandle, sql: str) -> int: ...
    def drop_branch(self, branch: BranchHandle) -> None: ...


class DiffAnalyzerProtocol(Protocol):
    def analyze(
        self,
        branch: BranchHandle,
        sql: str,
        policy: PolicyConfig,
    ) -> SemanticDiffReport: ...


class MergeCoordinatorProtocol(Protocol):
    def detect_drift(
        self,
        branch: BranchHandle,
        diff_report: SemanticDiffReport,
    ) -> list[DriftConflict]: ...

    def apply_idempotently(
        self,
        decision_id: str,
        ticket: Ticket,
        branch: BranchHandle,
        diff_report: SemanticDiffReport,
        *,
        simulate_crash_before_commit: bool = False,
    ) -> tuple[str, bool]: ...


class AuditStoreProtocol(Protocol):
    def append(self, record: AuditRecord) -> None: ...
    def query_recent(self, limit: int = 100) -> list[dict[str, Any]]: ...
    def count_by_decision_id(self, decision_id: str) -> int: ...
    def summary_stats(self) -> dict[str, Any]: ...


class AgentAdapterProtocol(Protocol):
    def propose_action(self, ticket: Ticket) -> ProposedAction: ...
