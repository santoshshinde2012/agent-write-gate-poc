"""End-to-end API and full 4-experiment suite verification."""

from __future__ import annotations

from fastapi.testclient import TestClient

from agent_write_gate.api.app import create_app


def test_full_experiment_suite_via_api(settings):
    app = create_app(settings)
    client = TestClient(app)

    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_run = client.post("/api/experiments/run")
    assert r_run.status_code == 200
    data = r_run.json()
    assert len(data["experiments"]) == 4
    assert all(e["passed"] is True for e in data["experiments"])
    assert data["shadow_summary"]["total_tickets"] == 25
    assert data["shadow_summary"]["false_positives_missed_hazard"] == 0

    r_audit = client.get("/api/audit")
    assert r_audit.status_code == 200
    assert r_audit.json()["summary"]["total_events"] == 28
