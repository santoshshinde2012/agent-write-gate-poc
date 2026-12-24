.PHONY: up down seed api ui experiments test clean

up:
	docker compose up -d postgres

down:
	docker compose down -v

seed:
	.venv/bin/python scripts/seed_db.py

api:
	.venv/bin/uvicorn agent_write_gate.api.app:app --host 127.0.0.1 --port 8101

ui:
	.venv/bin/streamlit run src/agent_write_gate/ui/dashboard.py --server.port 8501 --server.address 127.0.0.1

experiments:
	.venv/bin/python scripts/run_experiments.py

test:
	.venv/bin/pytest -v

clean:
	rm -rf data/ .pytest_cache/ __pycache__/
