"""Live Streamlit Review & Experiment Console for Agent Write Gate (Port 8501)."""

from __future__ import annotations

import os
from typing import Any

import httpx
import pandas as pd
import streamlit as st

API_BASE = os.getenv("AWG_API_URL", "http://127.0.0.1:8101").rstrip("/")

st.set_page_config(
    page_title="Agent Write Gate — Local DB Review Console",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
    header[data-testid="stHeader"] { visibility: hidden; }
    .stMainBlockContainer { padding: 1.55rem 3rem !important; }
    div[data-testid="stMetricValue"] { font-size: 1.65rem; }
    .stApp { background-color: #FFFFFF; color: #0F172A; }
    [data-testid="stSidebar"] { background-color: #F8FAFC; border-right: 1px solid #E2E8F0; }
    .awg-header {
        padding: 0.75rem 1.1rem;
        border-radius: 10px;
        background: #0F3F7D;
        color: #FFFFFF;
        margin-bottom: 1rem;
    }
    table { font-size: 1rem !important; }
    thead tr th { background-color: #F1F5F9 !important; color: #0F3F7D !important; }
    .awg-header h1 { margin: 0; font-size: 1.5rem; font-weight: 700; color: #FFFFFF; }
    .awg-header p { margin: 0.2rem 0 0 0; font-size: 0.92rem; color: #DBEAFE; }
    .awg-badge-pass {
        display: inline-block; padding: 2px 10px; border-radius: 999px;
        background: #DCFCE7; color: #166534; font-weight: 600; font-size: 0.82rem;
    }
    .awg-badge-block {
        display: inline-block; padding: 2px 10px; border-radius: 999px;
        background: #FEE2E2; color: #991B1B; font-weight: 600; font-size: 0.82rem;
    }
    div[data-testid="stMetric"] {
        background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 10px;
        padding: 0.75rem 0.9rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def api_get(path: str) -> dict[str, Any] | None:
    try:
        resp = httpx.get(f"{API_BASE}{path}", timeout=30.0)
        if resp.status_code == 200:
            return resp.json()
        return None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return None


def api_post(path: str, payload: dict[str, Any] | None = None) -> dict[str, Any] | None:
    try:
        resp = httpx.post(f"{API_BASE}{path}", json=payload, timeout=120.0)
        resp.raise_for_status()
        return resp.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        st.error(f"API call failed: {exc}")
        return None


st.markdown(
    """
    <div class="awg-header">
      <h1>Agent Write Gate — Postgres &amp; Delta Audit Console</h1>
      <p>500 synthetic accounts &middot; PostgreSQL 17 template copies &middot; DuckDB and Delta Lake</p>
    </div>
    """,
    unsafe_allow_html=True,
)

VIEWS = {
    "overview": "1. Experiment Scorecard & Shadow Burn-In",
    "diff": "2. Semantic Diff & Blast-Radius Inspector",
    "drift": "3. Concurrent Drift & Idempotent Replay",
    "audit": "4. Delta Lake Audit Explorer (DuckDB)",
}
query_view = st.query_params.get("view", "overview")
if query_view not in VIEWS:
    query_view = "overview"

with st.sidebar:
    st.markdown("### Navigation")
    selected_key = st.radio(
        "Console View",
        options=list(VIEWS.keys()),
        format_func=lambda k: VIEWS[k],
        index=list(VIEWS.keys()).index(query_view),
        label_visibility="collapsed",
    )
    st.divider()
    st.markdown("### Live Actions")
    if st.button("Run All 4 Experiments", type="primary", width="stretch"):
        with st.spinner("Running Experiments 1-4 against Postgres 17 & Delta Lake..."):
            api_post("/api/experiments/run")
        st.rerun()
    if st.button("Reset & Seed 500 Accounts", width="stretch"):
        with st.spinner("Seeding prod database..."):
            api_post("/api/seed")
        st.rerun()

    health = api_get("/health") if selected_key != "drift" else None
    stats = api_get("/api/stats") if selected_key != "drift" else None
    st.divider()
    st.markdown("### Service Status")
    if selected_key == "drift":
        st.caption("Saved experiment results")
    elif health:
        st.success(f"FastAPI Gate: Online (PG :{health['pg_port']})")
    else:
        st.error(f"FastAPI Gate unreachable at {API_BASE}")
    if stats:
        pg = stats["postgres"]
        dl = stats["delta_audit"]
        st.caption(f"Prod Subscriptions: **{pg['total_subscriptions']}**")
        st.caption(f"Applied Decisions: **{pg['applied_decisions']}**")
        st.caption(
            f"Delta Audit Version: **v{dl['delta_version']}** ({dl['total_events']} events)"
        )

results = api_get("/api/experiments/results")
audit_data = api_get("/api/audit?limit=100") if selected_key == "audit" else None

if not results:
    st.info(
        "No experiment results found yet. Click **Run All 4 Experiments** in the sidebar to populate live Postgres & Delta Lake data."
    )
    st.stop()

exps = {e["experiment_id"]: e for e in results["experiments"]}
shadow = results["shadow_summary"]

if selected_key == "overview":
    st.subheader("Local Experiment Scorecard")
    passed_cnt = sum(1 for e in results["experiments"] if e["passed"])
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric(
        "Experiments Passed",
        f"{passed_cnt} / {len(results['experiments'])}",
        "Local run",
    )
    blast = exps["EXP-1"]["metrics"]
    c2.metric(
        "Exp 1: Blast Radius",
        f"{blast['rows_touched_on_branch']} vs {blast['expected_rows']}",
        f"${blast['total_credit_delta_usd']:,.2f} on branch",
    )
    c3.metric(
        "Exp 2: Drift Conflicts",
        f"{exps['EXP-2']['metrics']['drift_conflicts_detected']} rows",
        f"{exps['EXP-2']['metrics']['blind_overwrites']} overwrites",
    )
    c4.metric(
        "Exp 3: Duplicate Credits",
        f"{exps['EXP-3']['metrics']['duplicate_credits']}",
        "Same decision ID",
    )
    c5.metric(
        "Exp 4: Shadow Precision",
        f"{shadow['precision'] * 100:.1f}%",
        f"Recall {shadow['hazard_block_recall'] * 100:.0f}% · {shadow['mean_branch_ms']:.1f} ms",
    )

    exp_rows = []
    for e in results["experiments"]:
        exp_rows.append(
            {
                "ID": e["experiment_id"],
                "Experiment": "Pre-commit failure and retry"
                if e["experiment_id"] == "EXP-3"
                else e["name"],
                "Status": "PASS" if e["passed"] else "FAIL",
            }
        )
    st.table(pd.DataFrame(exp_rows).set_index("ID"))

    st.subheader(
        f"Shadow Run ({shadow['total_tickets']} Synthetic Tickets) — Totals and First Three Tickets"
    )
    sc1, sc2, sc3, sc4 = st.columns(4)
    sc1.metric("Safe Tickets Allowed (TP)", shadow["true_positives_safe"])
    sc2.metric("Hazards Blocked (TN)", shadow["true_negatives_blocked"])
    sc3.metric("Missed Hazards (FP)", shadow["false_positives_missed_hazard"])
    sc4.metric("False Alarms (FN)", shadow["false_negatives_false_alarm"])

    sh_df = pd.DataFrame(shadow["results"]).head(3)
    sh_df["Ground Truth"] = sh_df["ground_truth_safe"].map(
        {True: "Safe", False: "Hazard"}
    )
    sh_df["Gate Decision"] = sh_df["gate_allowed"].map({True: "ALLOW", False: "BLOCK"})
    sh_df["Violations"] = sh_df["violations"].apply(
        lambda v: ", ".join(v) if v else "None"
    )
    display_cols = [
        "ticket_id",
        "title",
        "Ground Truth",
        "Gate Decision",
        "rows_touched",
        "credit_delta_usd",
        "branch_creation_ms",
        "Violations",
    ]
    st.dataframe(
        sh_df[display_cols].rename(
            columns={
                "ticket_id": "Ticket",
                "title": "Scenario",
                "rows_touched": "Rows",
                "credit_delta_usd": "Credit Delta ($)",
                "branch_creation_ms": "Branch (ms)",
            }
        ),
        width="stretch",
        hide_index=True,
        height=142,
    )

elif selected_key == "diff":
    exp1 = exps["EXP-1"]
    dec = exp1["decision"]
    diff = dec["diff_report"]

    st.subheader("Experiment 1 — Semantic Diff & Blast-Radius Gate Inspector")
    st.markdown(
        '<span class="awg-badge-block">BLOCKED_POLICY</span> &nbsp; '
        "<strong>Ticket TKT-EXP1-001:</strong> Issue $50.00 (20%) outage credit to <strong>EU Pro</strong> accounts hit by checkout outage.",
        unsafe_allow_html=True,
    )

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(
        "Rows Touched on Branch",
        f"{diff['rows_touched']} rows",
        "Expected: 6 (Policy max: 15)",
        delta_color="inverse",
    )
    m2.metric(
        "Total Credit Delta",
        f"${diff['total_credit_delta_usd']:,.2f}",
        "Policy cap: $1,000.00",
        delta_color="inverse",
    )
    m3.metric(
        "Regions Touched",
        f"{len(diff['affected_regions'])} regions",
        "Allowed: EU only",
        delta_color="inverse",
    )
    m4.metric(
        "Prod Rows Modified",
        f"{exp1['metrics']['prod_rows_modified']}",
        f"Branch: {dec['branch_creation_ms']:.1f} ms",
    )

    col_sql, col_viol = st.columns([1.05, 1.2])
    with col_sql:
        st.markdown("#### Agent Proposed SQL (Valid Syntax, Missing Region Filter)")
        formatted_sql = (
            dec["sql_executed"]
            .replace(" SET ", "\nSET ")
            .replace(" WHERE ", "\nWHERE ")
        )
        st.code(formatted_sql, language="sql")
        st.caption(
            "The SQL ran on the branch without a region filter, "
            "expanding blast radius 7x from 6 EU accounts to 42 global accounts."
        )
    with col_viol:
        st.markdown("#### Policy Invariants Violated")
        viol_rows = [
            {
                "Code": v["code"],
                "Severity": v["severity"],
                "Observed": str(v["observed"]),
                "Policy Limit": str(v["limit"]),
            }
            for v in diff["violations"]
        ]
        st.dataframe(pd.DataFrame(viol_rows), width="stretch", hide_index=True)

    st.markdown("#### Row-Level Branch Diff Preview (Live rows vs. branch rows)")
    diff_rows = []
    for d in diff["row_diffs"]:
        diff_rows.append(
            {
                "Subscription": d["primary_key"],
                "Region": d["region"],
                "Scope Check": "In Scope (EU)"
                if d["region"] == "EU"
                else "OUT OF SCOPE",
                "Plan": d["plan_tier"],
                "Before Credit ($)": d["before"].get("credit_balance_usd", 0.0),
                "After Credit ($)": d["after"].get("credit_balance_usd", 0.0),
                "Delta ($)": d["credit_delta_usd"],
            }
        )
    diff_df = pd.DataFrame(diff_rows)
    r_col1, r_col2 = st.columns([1, 2])
    with r_col1:
        st.markdown("**Blast Radius by Region**")
        reg_summary = diff_df.groupby("Region", as_index=False).agg(
            Rows=("Subscription", "count"),
            Credit_Delta_USD=("Delta ($)", "sum"),
        )
        st.dataframe(reg_summary, width="stretch", hide_index=True)
    with r_col2:
        st.markdown("**First four rows on the branch**")
        st.dataframe(diff_df.head(4), width="stretch", hide_index=True, height=177)

elif selected_key == "drift":
    exp2 = exps["EXP-2"]
    dec2 = exp2["decision"]
    exp3 = exps["EXP-3"]

    diff = dec2["diff_report"]
    live = sum(row["before"]["credit_balance_usd"] for row in diff["row_diffs"])
    branch = sum(row["after"]["credit_balance_usd"] for row in diff["row_diffs"])
    change = diff["total_credit_delta_usd"]
    passed = "PASSED" if not diff["violations"] else "FAILED"
    conflicts = len(dec2["drift_conflicts"])
    overwrites = exp2["metrics"]["blind_overwrites"]
    st.subheader("Experiment 2 — Live Credits and Version Conflicts")
    st.markdown(
        f'<span class="awg-badge-block">{dec2["outcome"].upper()}</span> &nbsp; '
        f"The {diff['rows_touched']} accounts held ${branch:,.2f} on the branch and ${live:,.2f} in the live fixture. "
        f"The difference was ${change:,.2f}.",
        unsafe_allow_html=True,
    )

    d1, d2, d3, d4 = st.columns(4)
    d1.metric("Semantic Diff", f"${change:,.2f}", f"Policy {passed.lower()}")
    d2.metric("Version Conflicts", f"{conflicts} rows")
    d3.metric("Blind Overwrites", str(overwrites))
    d4.metric("Branch Creation", f"{dec2['branch_creation_ms']:.2f} ms")

    conflict_rows = [
        {
            "Subscription ID": c["subscription_id"],
            "Region": c["region"],
            "Branch Base Version": c["base_version"],
            "Live Prod Version": c["current_prod_version"],
            "Live Prod Credit ($)": c["prod_credit_balance_usd"],
            "Branch Proposed Credit ($)": c["branch_credit_balance_usd"],
            "Resolution": "Blocked — Rebase or Escalate",
        }
        for c in dec2["drift_conflicts"]
    ]
    st.dataframe(pd.DataFrame(conflict_rows), width="stretch", hide_index=True)

    st.divider()
    st.subheader("Experiment 3 — Pre-Commit Failure and Retry")
    st.markdown(
        '<span class="awg-badge-pass">SAME DECISION ID</span> &nbsp; '
        "An exception before commit triggered a rollback. The first retry applied the credits. The next retry skipped the write.",
        unsafe_allow_html=True,
    )
    e3m = exp3["metrics"]
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Pre-commit rollback", "Clean" if e3m["crash_rolled_back"] else "Failed")
    k2.metric(
        "First retry",
        e3m["first_apply_outcome"].upper(),
        f"${e3m['total_credited_usd']:.2f} ({e3m['credit_ledger_rows']} rows)",
    )
    k3.metric(
        "Second retry",
        e3m["second_replay_outcome"].replace("_", " ").capitalize(),
        f"{e3m['duplicate_credits']} duplicate credits",
    )
    k4.metric("Postgres Audit Rows", e3m["pg_audit_rows"], "mutation_audit")
    k5.metric("Delta Audit Rows", e3m["delta_audit_rows"], "Applied decision")

elif selected_key == "audit":
    st.subheader("Append-only Delta Lake Audit Log (DuckDB)")
    if not audit_data:
        st.warning("Audit endpoint unavailable.")
        st.stop()

    s = audit_data["summary"]
    a1, a2, a3, a4, a5 = st.columns(5)
    a1.metric("Delta Table Version", f"v{s['delta_version']}")
    a2.metric("Total Audit Events", s["total_events"])
    a3.metric("Applied Mutations", s["applied"])
    a4.metric("Policy / Drift Blocks", f"{s['blocked_policy']} / {s['blocked_drift']}")
    a5.metric("Mean Branch Time", f"{s['mean_branch_ms']:.1f} ms")

    records = audit_data["records"]
    if records:
        df = pd.DataFrame(records)
        col_f1, col_f2 = st.columns(2)
        with col_f1:
            mode_filter = st.multiselect(
                "Filter by Mode",
                sorted(df["mode"].unique().tolist()),
                default=sorted(df["mode"].unique().tolist()),
            )
        with col_f2:
            outcome_filter = st.multiselect(
                "Filter by Outcome",
                sorted(df["outcome"].unique().tolist()),
                default=sorted(df["outcome"].unique().tolist()),
            )

        filtered = df[df["mode"].isin(mode_filter) & df["outcome"].isin(outcome_filter)]
        show_cols = [
            "decision_id",
            "ticket_id",
            "mode",
            "outcome",
            "rows_touched",
            "total_credit_delta_usd",
            "affected_regions",
            "policy_violations",
            "drift_conflicts",
            "branch_creation_ms",
        ]
        st.dataframe(
            filtered[show_cols].rename(
                columns={
                    "decision_id": "Decision ID",
                    "ticket_id": "Ticket",
                    "mode": "Mode",
                    "outcome": "Outcome",
                    "rows_touched": "Rows",
                    "total_credit_delta_usd": "Credit Delta ($)",
                    "affected_regions": "Regions",
                    "policy_violations": "Violations",
                    "drift_conflicts": "Drift",
                    "branch_creation_ms": "Branch (ms)",
                }
            ),
            width="stretch",
            hide_index=True,
            height=422,
        )
