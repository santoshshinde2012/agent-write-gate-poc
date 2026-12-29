"""Short-lived Postgres connection factory cleanly supporting TEMPLATE branching."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from agent_write_gate.config import Settings


class PostgresConnectionFactory:
    """Provides short-lived connections to admin, prod, or branch databases."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def settings(self) -> Settings:
        return self._settings

    @contextmanager
    def connect(
        self,
        dbname: str | None = None,
        *,
        autocommit: bool = False,
    ) -> Iterator[psycopg.Connection]:
        conn = psycopg.connect(
            self._settings.dsn(dbname),
            autocommit=autocommit,
            row_factory=dict_row,
        )
        try:
            yield conn
        finally:
            conn.close()
