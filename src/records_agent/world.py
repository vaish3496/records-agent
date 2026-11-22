"""Adapter over stubs/world.py: the outside world (fax, email, phone) and CMS writes.

The stub module is loaded from its file so it stays exactly as provided. Its WORLD.now
is the single clock for the whole system.
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from records_agent.config import STUBS_DIR

_spec = importlib.util.spec_from_file_location("records_world_stub", STUBS_DIR / "world.py")
stub = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = stub  # dataclasses need the module registered while it executes
_spec.loader.exec_module(stub)

WORLD = stub.WORLD


def now() -> datetime:
    return WORLD.now


def set_now(value: datetime) -> None:
    WORLD.now = value


def local_now(timezone: str) -> datetime:
    return WORLD.now.astimezone(ZoneInfo(timezone))


# The simulated directory is revealed by a successful call, not by CMS contact reads.
_ROI_DIRECTORY = {"p-201": {"name": "ClearPath ROI", "fax": "312-555-0911", "phone": "312-555-0320"}}


def roi_vendor(contact_id: str) -> dict[str, str] | None:
    return _ROI_DIRECTORY.get(contact_id)


def place_call(number: str, purpose: str, voicemail: bool, project_id: int) -> dict[str, Any]:
    vendor = next((item for item in _ROI_DIRECTORY.values() if item["phone"].replace("-", "") == number), None)
    return stub.place_call(number, purpose, voicemail, project_id=project_id, answered_by=vendor)
