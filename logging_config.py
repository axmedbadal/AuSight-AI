"""Structured logging configuration for AuSight AI."""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

_DEFAULT_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_CONFIGURED = False


def configure_logging(
    level: str | None = None,
    logs_dir: str | Path = "logs",
    log_filename: str = "ausight_ai.log",
) -> logging.Logger:
    """Configure root and ``ausight_ai`` loggers with console and rotating file handlers."""
    global _CONFIGURED
    resolved_level_name = (level or os.getenv("LOG_LEVEL") or "INFO").upper()
    resolved_level = getattr(logging, resolved_level_name, logging.INFO)

    package_logger = logging.getLogger("ausight_ai")
    package_logger.setLevel(resolved_level)

    root_logger = logging.getLogger()
    if not _CONFIGURED:
        root_logger.setLevel(resolved_level)
        formatter = logging.Formatter(_DEFAULT_FORMAT)

        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(resolved_level)
        stream_handler.setFormatter(formatter)
        root_logger.addHandler(stream_handler)

        try:
            log_path = Path(logs_dir)
            log_path.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                log_path / log_filename,
                maxBytes=5 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
            )
            file_handler.setLevel(resolved_level)
            file_handler.setFormatter(formatter)
            root_logger.addHandler(file_handler)
        except OSError:
            package_logger.warning("Could not initialize file logging in %s", logs_dir)

        _CONFIGURED = True
    else:
        root_logger.setLevel(resolved_level)
        for handler in root_logger.handlers:
            handler.setLevel(resolved_level)

    return package_logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under ``ausight_ai`` when appropriate."""
    if not _CONFIGURED:
        configure_logging()
    return logging.getLogger(name)
