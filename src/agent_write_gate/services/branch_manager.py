"""Full PostgreSQL database copies via CREATE DATABASE ... TEMPLATE."""

from __future__ import annotations

import re
import time

import psycopg

from agent_write_gate.db.connection import PostgresConnectionFactory
from agent_write_gate.domain.models import BranchHandle

_SAFE_IDENT_RE = re.compile(r"[^a-z0-9_]")


class PostgresBranchManager:
    """Creates and tears down isolated Postgres branch databases cloned from prod."""

    def __init__(self, conn_factory: PostgresConnectionFactory) -> None:
        self._conn_factory = conn_factory

    def create_branch(self, run_id: str) -> BranchHandle:
        safe_id = _SAFE_IDENT_RE.sub("_", run_id.lower())[:40]
        branch_name = f"branch_{safe_id}"
        prod_db = self._conn_factory.settings.pg_prod_db
        admin_db = self._conn_factory.settings.pg_admin_db

        # Snapshot base row_version map from prod before branching
        base_versions = self._snapshot_versions(prod_db)

        t0 = time.perf_counter()
        last_err: Exception | None = None
        for attempt in range(10):
            try:
                with (
                    self._conn_factory.connect(admin_db, autocommit=True) as conn,
                    conn.cursor() as cur,
                ):
                    cur.execute(
                        """
                        SELECT pg_terminate_backend(pid)
                        FROM pg_stat_activity
                        WHERE datname = %s
                          AND pid <> pg_backend_pid()
                          AND state = 'idle'
                        """,
                        (prod_db,),
                    )
                    cur.execute(f'DROP DATABASE IF EXISTS "{branch_name}"')
                    cur.execute(f'CREATE DATABASE "{branch_name}" TEMPLATE "{prod_db}"')
                last_err = None
                break
            except psycopg.errors.ObjectInUse as exc:
                last_err = exc
                time.sleep(0.05 * (attempt + 1))

        if last_err is not None:
            raise last_err

        creation_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return BranchHandle(
            branch_name=branch_name,
            source_db=prod_db,
            creation_ms=creation_ms,
            base_versions=base_versions,
        )

    def execute_on_branch(self, branch: BranchHandle, sql: str) -> int:
        """Executes the proposed SQL mutation on the isolated branch database."""
        with self._conn_factory.connect(branch.branch_name) as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                affected = (
                    cur.rowcount
                    if cur.rowcount is not None and cur.rowcount >= 0
                    else 0
                )
            conn.commit()
        return affected

    def drop_branch(self, branch: BranchHandle) -> None:
        """Terminates any remaining sessions on the branch and drops the branch database."""
        admin_db = self._conn_factory.settings.pg_admin_db
        with (
            self._conn_factory.connect(admin_db, autocommit=True) as conn,
            conn.cursor() as cur,
        ):
            cur.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid()
                """,
                (branch.branch_name,),
            )
            cur.execute(f'DROP DATABASE IF EXISTS "{branch.branch_name}"')

    def _snapshot_versions(self, dbname: str) -> dict[str, int]:
        with (
            self._conn_factory.connect(dbname) as conn,
            conn.cursor() as cur,
        ):
            cur.execute("SELECT subscription_id, row_version FROM subscriptions")
            return {
                row["subscription_id"]: int(row["row_version"])
                for row in cur.fetchall()
            }
