"""Policy invariants enforced by the Semantic Diff & Blast-Radius Gate."""

from __future__ import annotations

from pydantic import BaseModel, Field


class PolicyConfig(BaseModel):
    """Configurable business and safety invariants for database write gating."""

    max_rows_touched: int = Field(default=15, ge=1)
    max_total_credit_delta_usd: float = Field(default=1000.0, ge=0.0)
    max_credit_ratio_of_monthly_fee: float = Field(default=1.0, ge=0.0)
    allow_destructive_sql: bool = Field(default=False)
    allow_status_churn: bool = Field(default=False)
    allowed_regions: list[str] | None = Field(default=None)
    require_non_empty_diff: bool = Field(default=True)
