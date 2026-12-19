# Contributing to AuSight AI

Thank you for contributing to AuSight AI!

## Hard Rules Before Opening a PR

1. **Paper Trading Only:** Never add real-money order placement, live broker execution adapters, or trade-permission API keys.
2. **Fail-Closed Discipline:** Any new check in `SignalIntegrityGate` or `RiskManager` must reject on missing data or exceptions.
3. **No Data Leakage:** ML trainers and features must be strictly causal and chronologically split.
4. **No CDN Assets:** Keep all dashboard UI assets self-contained in `monitoring_system/static/`.

---

## Development Setup & Pre-PR Checks

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

Run every check before pushing:

```bash
make compile
make lint
make typecheck
make test
make test-smoke
```

All checks must pass cleanly without skipping assertions or adding `# noqa` suppressions for real issues.
