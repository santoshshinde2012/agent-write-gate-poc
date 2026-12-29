"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    pg_host: str = os.getenv("AWG_PG_HOST", "127.0.0.1")
    pg_port: int = int(os.getenv("AWG_PG_PORT", "5433"))
    pg_user: str = os.getenv("AWG_PG_USER", "awg_admin")
    pg_password: str = os.getenv("AWG_PG_PASSWORD", "awg_local_pass")
    pg_prod_db: str = os.getenv("AWG_PG_DB", "prod")
    pg_admin_db: str = os.getenv("AWG_PG_ADMIN_DB", "postgres")
    delta_path: Path = Path(os.getenv("AWG_DELTA_PATH", "data/delta/mutation_audit"))
    results_path: Path = Path(
        os.getenv("AWG_RESULTS_PATH", "data/experiment_results.json")
    )
    api_host: str = os.getenv("AWG_API_HOST", "127.0.0.1")
    api_port: int = int(os.getenv("AWG_API_PORT", "8101"))
    ollama_url: str = os.getenv("AWG_OLLAMA_URL", "")
    ollama_model: str = os.getenv("AWG_OLLAMA_MODEL", "qwen2.5:14b")
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")

    def dsn(self, dbname: str | None = None) -> str:
        target = dbname or self.pg_prod_db
        return (
            f"host={self.pg_host} port={self.pg_port} dbname={target} "
            f"user={self.pg_user} password={self.pg_password}"
        )


def get_settings() -> Settings:
    return Settings()
