"""Content tree for engine tests: the shipped content/ with the demo program set (tests/data/programs_demo.yaml:
morning_magic, talk_hour with its approval-required show format, night_owls, all_day) in place of the
station's real schedule, so approval, show-format and persona tests do not depend on the live schedule."""
from __future__ import annotations

import atexit
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO_PROGRAMS = Path(__file__).resolve().parent / "data" / "programs_demo.yaml"
# The station's real schedule (18 shows + the disabled demo programs + all_day), as migrated into the DB.
# content/programs.yaml itself is legacy now (programs live in the database) and may be commented out.
STATION_PROGRAMS = Path(__file__).resolve().parent / "data" / "programs_station.yaml"


def demo_content(dst) -> Path:
    dst = Path(dst)
    shutil.copytree(ROOT / "content", dst, dirs_exist_ok=True)
    shutil.copyfile(DEMO_PROGRAMS, dst / "programs.yaml")
    return dst


def station_content(dst) -> Path:
    dst = Path(dst)
    shutil.copytree(ROOT / "content", dst, dirs_exist_ok=True)
    shutil.copyfile(STATION_PROGRAMS, dst / "programs.yaml")
    return dst


def shared_demo_content() -> Path:
    """One read-only demo tree per test process."""
    global _SHARED
    if _SHARED is None:
        tmp = tempfile.mkdtemp(prefix="airj-demo-content-")
        atexit.register(shutil.rmtree, tmp, True)
        _SHARED = demo_content(Path(tmp) / "content")
    return _SHARED


_SHARED: Path | None = None
