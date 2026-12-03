"""Minimal application entry point for an agentic project."""
from __future__ import annotations

from agentic_framework import AgenticAppSettings

from .agents.supervisor import supervisor_agent


def main() -> None:
    settings = AgenticAppSettings.from_env(app_name="agentic-project")
    print(f"{settings.app_name} ready with supervisor: {supervisor_agent.name}")


if __name__ == "__main__":
    main()
