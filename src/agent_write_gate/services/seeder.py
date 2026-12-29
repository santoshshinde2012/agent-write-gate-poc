"""Deterministic 500-account SaaS Subscription & Credits Desk database seeder."""

from __future__ import annotations

from dataclasses import dataclass

from agent_write_gate.db.connection import PostgresConnectionFactory
from agent_write_gate.db.schema import SCHEMA_DDL

TIER_FEES = {
    "Starter": 49.00,
    "Pro": 250.00,
    "Enterprise": 1200.00,
}

COMPANY_PREFIXES = [
    "Northstar",
    "Cobalt",
    "Meridian",
    "Vertex",
    "Lumen",
    "Helios",
    "Cinder",
    "Aether",
    "Stratos",
    "Keystone",
    "Harbor",
    "Summit",
    "Beacon",
    "Vanguard",
    "Alder",
    "Solstice",
    "Quarry",
    "Boreal",
    "Cascade",
    "Juniper",
]

COMPANY_SUFFIXES = [
    "Labs",
    "Cloud",
    "Systems",
    "Analytics",
    "Commerce",
    "Logistics",
    "Health",
    "Finance",
    "Robotics",
    "Media",
]


@dataclass(frozen=True)
class SeedSummary:
    total_customers: int
    total_subscriptions: int
    eu_pro_outage: int
    total_pro_outage: int
    apac_starter_outage: int


class DatabaseSeeder:
    """Seeds the prod database with 500 deterministic SaaS accounts."""

    def __init__(self, conn_factory: PostgresConnectionFactory) -> None:
        self._conn_factory = conn_factory

    def reset_and_seed(self) -> SeedSummary:
        """Drops and recreates tables in prod, then inserts 500 deterministic accounts."""
        self._ensure_prod_database()
        rows = self._build_seed_rows()

        with self._conn_factory.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(SCHEMA_DDL)
                cur.executemany(
                    """
                    INSERT INTO customers (customer_id, company_name, region, tier, status)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            r["customer_id"],
                            r["company_name"],
                            r["region"],
                            r["tier"],
                            r["cust_status"],
                        )
                        for r in rows
                    ],
                )
                cur.executemany(
                    """
                    INSERT INTO subscriptions (
                        subscription_id, customer_id, region, plan_tier,
                        monthly_fee_usd, credit_balance_usd, status, outage_impacted
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            r["subscription_id"],
                            r["customer_id"],
                            r["region"],
                            r["tier"],
                            r["monthly_fee_usd"],
                            r["credit_balance_usd"],
                            r["sub_status"],
                            r["outage_impacted"],
                        )
                        for r in rows
                    ],
                )
            conn.commit()

        eu_pro_outage = sum(
            1
            for r in rows
            if r["region"] == "EU" and r["tier"] == "Pro" and r["outage_impacted"]
        )
        total_pro_outage = sum(
            1 for r in rows if r["tier"] == "Pro" and r["outage_impacted"]
        )
        apac_starter_outage = sum(
            1
            for r in rows
            if r["region"] == "APAC" and r["tier"] == "Starter" and r["outage_impacted"]
        )
        return SeedSummary(
            total_customers=len(rows),
            total_subscriptions=len(rows),
            eu_pro_outage=eu_pro_outage,
            total_pro_outage=total_pro_outage,
            apac_starter_outage=apac_starter_outage,
        )

    def _ensure_prod_database(self) -> None:
        prod_db = self._conn_factory.settings.pg_prod_db
        with (
            self._conn_factory.connect(
                self._conn_factory.settings.pg_admin_db, autocommit=True
            ) as conn,
            conn.cursor() as cur,
        ):
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (prod_db,))
            if cur.fetchone() is None:
                cur.execute(f'CREATE DATABASE "{prod_db}"')

    def _build_seed_rows(self) -> list[dict]:
        """Constructs 500 deterministic accounts with exact outage cohorts for experiments."""
        # Controlled outage cohorts:
        # - 6 EU Pro outage_impacted=True
        # - 16 US Pro outage_impacted=True
        # - 12 APAC Pro outage_impacted=True
        # - 8 LATAM Pro outage_impacted=True
        #   => Total Pro outage_impacted=True = 42 rows (Exp 1 & Exp 2)
        # - 4 APAC Starter outage_impacted=True (Exp 3)
        # - 5 US Starter outage_impacted=True
        # - 3 EU Starter outage_impacted=True
        # - 2 EU Enterprise outage_impacted=True
        # - 3 US Enterprise outage_impacted=True
        cohorts: list[tuple[str, str, bool, str, int]] = [
            ("EU", "Pro", True, "active", 6),
            ("US", "Pro", True, "active", 16),
            ("APAC", "Pro", True, "active", 12),
            ("LATAM", "Pro", True, "active", 8),
            ("APAC", "Starter", True, "active", 4),
            ("US", "Starter", True, "active", 5),
            ("EU", "Starter", True, "active", 3),
            ("EU", "Enterprise", True, "active", 2),
            ("US", "Enterprise", True, "active", 3),
        ]

        rows: list[dict] = []
        idx = 1

        def add_row(region: str, tier: str, outage: bool, sub_status: str) -> None:
            nonlocal idx
            prefix = COMPANY_PREFIXES[(idx - 1) % len(COMPANY_PREFIXES)]
            suffix = COMPANY_SUFFIXES[
                ((idx - 1) // len(COMPANY_PREFIXES)) % len(COMPANY_SUFFIXES)
            ]
            rows.append(
                {
                    "customer_id": f"CUST-{idx:04d}",
                    "subscription_id": f"SUB-{idx:04d}",
                    "company_name": f"{prefix} {suffix} {idx:03d}",
                    "region": region,
                    "tier": tier,
                    "monthly_fee_usd": TIER_FEES[tier],
                    "credit_balance_usd": 0.00,
                    "cust_status": "active" if sub_status != "paused" else "paused",
                    "sub_status": sub_status,
                    "outage_impacted": outage,
                }
            )
            idx += 1

        for region, tier, outage, status, count in cohorts:
            for _ in range(count):
                add_row(region, tier, outage, status)

        regions = ["EU", "US", "APAC", "LATAM"]
        tiers = ["Starter", "Pro", "Enterprise"]
        statuses = ["active", "active", "active", "active", "paused", "past_due"]

        while len(rows) < 500:
            r = regions[(idx - 1) % len(regions)]
            t = tiers[(idx - 1) % len(tiers)]
            s = statuses[(idx - 1) % len(statuses)]
            add_row(r, t, False, s)

        return rows
