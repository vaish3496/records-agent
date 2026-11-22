"""Stub outside world for the records request agent take-home.

Every function only records the call in WORLD.log and returns a fake result.
Nothing is sent anywhere. Change, wrap or extend these however you like.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# "Now" for the exercise. Override in tests, e.g. WORLD.now = datetime(...).
WORLD_NOW = datetime(2026, 11, 21, 2, 15, tzinfo=timezone.utc)

_ids = itertools.count(1000)


@dataclass
class World:
    now: datetime = WORLD_NOW
    log: list[dict[str, Any]] = field(default_factory=list)

    def _record(self, action: str, **kwargs: Any) -> dict[str, Any]:
        entry = {"id": next(_ids), "action": action, "at": self.now.isoformat(), **kwargs}
        self.log.append(entry)
        return entry


WORLD = World()


def send_fax(to_number: str, document: str, cover_note: str = "", project_id: int | None = None) -> dict:
    """Fax a document. `document` is any text or file reference you produce."""
    return WORLD._record("send_fax", to=to_number, document=document, cover_note=cover_note, project_id=project_id)


def send_email(to_address: str, subject: str, body: str, attachments: list[str] | None = None,
               project_id: int | None = None) -> dict:
    return WORLD._record("send_email", to=to_address, subject=subject, body=body,
                         attachments=attachments or [], project_id=project_id)


def place_call(to_number: str, purpose: str, leave_voicemail: bool, project_id: int | None = None,
               *, answered_by: dict | None = None) -> dict:
    """Place a phone call. Use a scripted answer when supplied, otherwise simulate no answer."""
    outcome = "answered" if answered_by else "voicemail" if leave_voicemail else "no_answer"
    return WORLD._record("place_call", to=to_number, purpose=purpose,
                         leave_voicemail=leave_voicemail, outcome=outcome, project_id=project_id,
                        **({"answer": answered_by} if answered_by else {}))


def post_comment(note_id: int, body: str) -> dict:
    """Comment on a task or note thread. Mentions go in the body (@user or +@user)."""
    return WORLD._record("post_comment", note_id=note_id, body=body)


def post_note(project_id: int, body: str) -> dict:
    """Create a new note on the project feed (a case note). Mentions go in the body."""
    return WORLD._record("post_note", project_id=project_id, body=body)


def complete_task(note_id: int) -> dict:
    return WORLD._record("complete_task", note_id=note_id)


def attach_document(project_id: int, filename: str, content: str) -> dict:
    """Store a generated document (e.g. a drafted letter) on the project."""
    return WORLD._record("attach_document", project_id=project_id, filename=filename, content=content)
