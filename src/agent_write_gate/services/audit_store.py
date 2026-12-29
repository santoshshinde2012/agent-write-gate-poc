"""Separate Delta Lake audit log backed by deltalake and queried via DuckDB."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
from deltalake import DeltaTable, write_deltalake

from agent_write_gate.domain.models import AuditRecord

_ARROW_SCHEMA = pa.schema(
    [
        ("audit_id", pa.string()),
        ("decision_id", pa.string()),
        ("ticket_id", pa.string()),
        ("mode", pa.string()),
        ("outcome", pa.string()),
        ("rows_touched", pa.int64()),
        ("total_credit_delta_usd", pa.float64()),
        ("affected_regions", pa.string()),
        ("policy_violations", pa.int64()),
        ("drift_conflicts", pa.int64()),
        ("branch_creation_ms", pa.float64()),
        ("total_latency_ms", pa.float64()),
        ("idempotent_replay", pa.bool_()),
        ("created_at_iso", pa.string()),
    ]
)


class DeltaAuditStore:
    """Appends gate decisions to a local Delta Lake table and queries via DuckDB."""

    def __init__(self, table_path: Path) -> None:
        self._table_path = table_path

    @property
    def table_path(self) -> Path:
        return self._table_path

    def reset(self) -> None:
        """Removes existing local Delta audit directory for a clean benchmark run."""
        if self._table_path.exists():
            import shutil

            shutil.rmtree(self._table_path)

    def append(self, record: AuditRecord) -> None:
        self._table_path.parent.mkdir(parents=True, exist_ok=True)
        table = pa.Table.from_pylist([record.model_dump()], schema=_ARROW_SCHEMA)
        mode = "append" if self._exists() else "overwrite"
        write_deltalake(str(self._table_path), table, mode=mode)

    def query_recent(self, limit: int = 100) -> list[dict[str, Any]]:
        if not self._exists():
            return []
        arrow_tbl = DeltaTable(str(self._table_path)).to_pyarrow_table(
            engine="datafusion"
        )
        con = duckdb.connect()
        try:
            con.register("mutation_audit_delta", arrow_tbl)
            cur = con.execute(
                """
                SELECT audit_id, decision_id, ticket_id, mode, outcome,
                       rows_touched, total_credit_delta_usd, affected_regions,
                       policy_violations, drift_conflicts, branch_creation_ms,
                       total_latency_ms, idempotent_replay, created_at_iso
                FROM mutation_audit_delta
                ORDER BY created_at_iso DESC
                LIMIT ?
                """,
                [limit],
            )
            cols = [desc[0] for desc in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        finally:
            con.close()

    def count_by_decision_id(self, decision_id: str) -> int:
        if not self._exists():
            return 0
        arrow_tbl = DeltaTable(str(self._table_path)).to_pyarrow_table(
            engine="datafusion"
        )
        con = duckdb.connect()
        try:
            con.register("mutation_audit_delta", arrow_tbl)
            row = con.execute(
                "SELECT COUNT(*) FROM mutation_audit_delta WHERE decision_id = ?",
                [decision_id],
            ).fetchone()
            return int(row[0]) if row else 0
        finally:
            con.close()

    def summary_stats(self) -> dict[str, Any]:
        if not self._exists():
            return {
                "total_events": 0,
                "applied": 0,
                "blocked_policy": 0,
                "blocked_drift": 0,
                "shadow_events": 0,
                "mean_branch_ms": 0.0,
                "delta_version": -1,
            }
        dt = DeltaTable(str(self._table_path))
        arrow_tbl = dt.to_pyarrow_table(engine="datafusion")
        con = duckdb.connect()
        try:
            con.register("mutation_audit_delta", arrow_tbl)
            row = con.execute(
                """
                SELECT
                    COUNT(*) AS total_events,
                    SUM(CASE WHEN outcome = 'applied' THEN 1 ELSE 0 END) AS applied,
                    SUM(CASE WHEN outcome = 'blocked_policy' THEN 1 ELSE 0 END) AS blocked_policy,
                    SUM(CASE WHEN outcome = 'blocked_drift' THEN 1 ELSE 0 END) AS blocked_drift,
                    SUM(CASE WHEN mode = 'shadow' THEN 1 ELSE 0 END) AS shadow_events,
                    ROUND(AVG(branch_creation_ms), 2) AS mean_branch_ms
                FROM mutation_audit_delta
                """
            ).fetchone()
            return {
                "total_events": int(row[0] or 0),
                "applied": int(row[1] or 0),
                "blocked_policy": int(row[2] or 0),
                "blocked_drift": int(row[3] or 0),
                "shadow_events": int(row[4] or 0),
                "mean_branch_ms": float(row[5] or 0.0),
                "delta_version": dt.version(),
            }
        finally:
            con.close()

    def _exists(self) -> bool:
        return (self._table_path / "_delta_log").exists()
