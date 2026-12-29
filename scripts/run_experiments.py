"""Run all 4 Agent Write Gate experiments end to end against Postgres + Delta Lake."""

from __future__ import annotations

import json

from agent_write_gate.config import get_settings
from agent_write_gate.experiments.runner import ExperimentSuiteRunner


def main() -> None:
    settings = get_settings()
    runner = ExperimentSuiteRunner(settings)
    results = runner.run_all(reset_state=True)
    for exp in results["experiments"]:
        status = "PASS" if exp["passed"] else "FAIL"
        print(f"[{status}] {exp['experiment_id']} — {exp['name']}")
        print(f"       {exp['summary']}")
    print("\nDelta Audit Summary:")
    print(json.dumps(results["delta_stats"], indent=2))
    if not all(exp["passed"] for exp in results["experiments"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
