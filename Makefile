.PHONY: help install test test-fast test-smoke lint typecheck compile audit run-dashboard

PYTHON ?= python

help:
	@echo "AuSight AI Makefile targets:"
	@echo "  install       Install runtime and dev dependencies"
	@echo "  test          Run full test suite (unit + integration + ML)"
	@echo "  test-fast     Run unit and integration tests (exclude smoke & slow ml)"
	@echo "  test-smoke    Run CLI and API smoke tests"
	@echo "  lint          Run ruff linter"
	@echo "  typecheck     Run mypy type checker"
	@echo "  compile       Byte-compile all Python modules"
	@echo "  audit         Run dependency audit"
	@echo "  run-dashboard Start Flask + Socket.IO dashboard on port 5000"

install:
	$(PYTHON) -m pip install -r requirements.txt -r requirements-dev.txt

compile:
	$(PYTHON) -m compileall -q .

lint:
	ruff check .

typecheck:
	mypy ausight_ai session_clock.py economic_calendar.py risk_manager.py signal_integrity_gate.py feed_health.py

test-fast:
	pytest -m "not smoke and not ml"

test-smoke:
	pytest -m smoke

test:
	pytest -m "not smoke" --timeout=180

audit:
	$(PYTHON) scripts/dependency_audit.py

run-dashboard:
	$(PYTHON) monitoring_system/monitoring_api.py
