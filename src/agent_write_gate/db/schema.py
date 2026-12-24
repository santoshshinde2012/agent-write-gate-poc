"""PostgreSQL schema for the SaaS Subscription & Credits Desk."""

SCHEMA_DDL = """
DROP TABLE IF EXISTS credit_ledger CASCADE;
DROP TABLE IF EXISTS mutation_audit CASCADE;
DROP TABLE IF EXISTS applied_decisions CASCADE;
DROP TABLE IF EXISTS subscriptions CASCADE;
DROP TABLE IF EXISTS customers CASCADE;

CREATE TABLE customers (
    customer_id TEXT PRIMARY KEY,
    company_name TEXT NOT NULL,
    region TEXT NOT NULL CHECK (region IN ('EU', 'US', 'APAC', 'LATAM')),
    tier TEXT NOT NULL CHECK (tier IN ('Starter', 'Pro', 'Enterprise')),
    status TEXT NOT NULL CHECK (status IN ('active', 'paused', 'churned')),
    row_version INT NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE subscriptions (
    subscription_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    region TEXT NOT NULL CHECK (region IN ('EU', 'US', 'APAC', 'LATAM')),
    plan_tier TEXT NOT NULL CHECK (plan_tier IN ('Starter', 'Pro', 'Enterprise')),
    monthly_fee_usd NUMERIC(10, 2) NOT NULL,
    credit_balance_usd NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
    status TEXT NOT NULL CHECK (status IN ('active', 'paused', 'past_due')),
    outage_impacted BOOLEAN NOT NULL DEFAULT FALSE,
    row_version INT NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE credit_ledger (
    credit_id TEXT PRIMARY KEY,
    subscription_id TEXT NOT NULL REFERENCES subscriptions(subscription_id),
    decision_id TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    amount_usd NUMERIC(10, 2) NOT NULL,
    reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE applied_decisions (
    decision_id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    branch_name TEXT NOT NULL,
    status TEXT NOT NULL,
    rows_affected INT NOT NULL,
    total_credit_delta_usd NUMERIC(12, 2) NOT NULL,
    payload_hash TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE mutation_audit (
    audit_id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL UNIQUE,
    ticket_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    outcome TEXT NOT NULL,
    rows_touched INT NOT NULL,
    credit_delta_usd NUMERIC(12, 2) NOT NULL,
    drift_conflicts INT NOT NULL DEFAULT 0,
    policy_violations INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_subscriptions_region_tier ON subscriptions(region, plan_tier);
CREATE INDEX idx_subscriptions_outage ON subscriptions(outage_impacted);
CREATE INDEX idx_credit_ledger_decision ON credit_ledger(decision_id);
"""
