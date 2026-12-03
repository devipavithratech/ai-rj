#!/usr/bin/env python3
"""Thin CLI wrapper — the actual generator lives in orchestrator/seed_demo_library.py so it
ships inside the orchestrator Docker image too (used there as a Kubernetes initContainer to
seed the PVC on first boot; see k8s/06-orchestrator.yaml). Kept here under the original path/name
so existing docs and commands (`python3 scripts/make_demo_library.py ./data`) keep working.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "orchestrator"))
from seed_demo_library import main  # noqa: E402

if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "./data-seed"))
