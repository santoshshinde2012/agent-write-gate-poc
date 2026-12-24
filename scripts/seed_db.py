#!/usr/bin/env python3
"""Reset and seed the 500-account SaaS Subscription & Credits Desk database."""

from __future__ import annotations

from agent_write_gate.config import get_settings
from agent_write_gate.db.connection import PostgresConnectionFactory
from agent_write_gate.services.seeder import DatabaseSeeder


def main() -> None:
    settings = get_settings()
    seeder = DatabaseSeeder(PostgresConnectionFactory(settings))
    summary = seeder.reset_and_seed()
    print(f"Seeded {summary.total_customers} customers / {summary.total_subscriptions} subscriptions.")
    print(
        f"Outage cohorts: EU Pro={summary.eu_pro_outage}, "
        f"All Pro={summary.total_pro_outage}, "
        f"APAC Starter={summary.apac_starter_outage}"
    )


if __name__ == "__main__":
    main()
