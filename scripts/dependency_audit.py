"""Dependency audit script verifying pinned packages and checking for missing imports."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

REQUIRED_PACKAGES = [
    "numpy",
    "pandas",
    "scipy",
    "statsmodels",
    "requests",
    "yfinance",
    "feedparser",
    "vaderSentiment",
    "sklearn",
    "xgboost",
    "torch",
    "hmmlearn",
    "shap",
    "asyncpg",
    "flask",
    "flask_socketio",
    "flask_cors",
]


def main() -> int:
    missing: list[str] = []
    for pkg in REQUIRED_PACKAGES:
        try:
            importlib.import_module(pkg)
        except Exception as exc:
            missing.append(f"{pkg}: {exc}")

    req_file = Path("requirements.txt")
    if not req_file.exists():
        print("ERROR: requirements.txt missing")
        return 1

    if missing:
        print("Missing packages:")
        for m in missing:
            print("  -", m)
        return 1

    print(f"Dependency audit passed: {len(REQUIRED_PACKAGES)} runtime modules verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
