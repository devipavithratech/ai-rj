"""Shared locations. CONTENT_DIR holds editable, versioned station content (programs, personas,
voices, clocks, guardrail lists); DATA_DIR holds runtime state and audio."""
from __future__ import annotations

import os
from pathlib import Path

ORCHESTRATOR_DIR = Path(__file__).resolve().parent
PROJECT_DIR = ORCHESTRATOR_DIR.parent


def content_dir() -> Path:
    return Path(os.environ.get("CONTENT_DIR", str(PROJECT_DIR / "content")))


def data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR", "/data"))


def secret(name: str, default: str = "") -> str:
    """Read NAME from Vault (when VAULT_ADDR is set), else the file named by NAME_FILE
    (Docker/Kubernetes secrets), else NAME (ENG-099). A key missing from Vault falls through."""
    if os.environ.get("VAULT_ADDR"):
        from vault_secrets import vault_secret
        value = vault_secret(name)
        if value is not None:
            return value
    path = os.environ.get(f"{name}_FILE")
    if path and Path(path).exists():
        return Path(path).read_text(encoding="utf-8").strip()
    return os.environ.get(name, default)


def consent_audio_dir() -> Path:
    """Recorded spoken consent (realtime calls, ENG-088/113). Purged with the listener retention period."""
    return Path(os.environ.get("CONSENT_AUDIO_DIR", str(data_dir() / "consent_audio")))


def storage_cache_dir() -> Path:
    """Local SSD cache for object storage (ENG-098). Under DATA_DIR so Liquidsoap (which mounts
    DATA_DIR read-only) can play cached files directly."""
    return Path(os.environ.get("STORAGE_CACHE_DIR", str(data_dir() / "objcache")))
