"""Small environment parsing helpers for agentic services."""
from __future__ import annotations

import os
from dataclasses import dataclass


def env_str(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    return default if value is None else int(value)


def env_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    return default if value is None else float(value)


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AgenticAppSettings:
    """Cross-project defaults for an ADK/MCP/RAG agentic application."""

    app_name: str = "agentic-app"
    model: str = "gemini-flash-latest"
    data_dir: str = "/data"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, app_name: str = "agentic-app") -> "AgenticAppSettings":
        return cls(
            app_name=env_str("AGENTIC_APP_NAME", app_name),
            model=env_str("ADK_MODEL", "gemini-flash-latest"),
            data_dir=env_str("DATA_DIR", "/data"),
            log_level=env_str("LOG_LEVEL", "INFO"),
        )
