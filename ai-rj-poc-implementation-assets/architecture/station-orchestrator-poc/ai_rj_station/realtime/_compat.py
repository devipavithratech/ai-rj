"""Make the flat orchestrator modules (rj_poc, guardrails, tts) importable from the realtime package."""
from __future__ import annotations

import sys
from pathlib import Path

ORCHESTRATOR_DIR = Path(__file__).resolve().parent.parent / "orchestrator"


def ensure_orchestrator_path() -> None:
    if str(ORCHESTRATOR_DIR) not in sys.path:
        sys.path.insert(0, str(ORCHESTRATOR_DIR))
