"""Drafts and approval requests.

A draft is immutable: revising a letter saves a new draft. Versions count per (task,
recipient), so staff see "Lakeshore Orthopedics v2" rather than a task-wide number.

An approval request records the moment casebot asks someone to approve specific drafts:
the comment, who was asked, and the exact drafts (with content hashes). Replies are then
interpreted against that request (thread_sync.py), so approvals bind to exactly what was
shown, and batch or partial approvals ("send the Midtown one") are expressible.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from records_agent import cms, world
from records_agent.db import ledger

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"


def content_hash(subject: str | None, body: str | None, attachments: list[str]) -> str:
    raw = json.dumps([subject, body, sorted(attachments)], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def label_for(recipient_name: str | None, version: int) -> str:
    return f"{recipient_name or 'Draft'} v{version}"


def save_draft(task_id: int, project_id: int, recipient_contact_id: str, subject: str, body: str,
               attachment_doc_ids: list[str]) -> dict[str, Any]:
    contact = cms.contact(recipient_contact_id) or {}
    name = contact.get("fullName") or recipient_contact_id
    digest = content_hash(subject, body, attachment_doc_ids)
    # Version assigned inside the INSERT so parallel saves can't collide. Drafts whose recipient
    # wasn't recorded (back-filled from old threads) count towards every recipient's numbering.
    cur = ledger().execute(
        "INSERT INTO drafts (task_id, project_id, recipient_contact_id, recipient_key, recipient_name, version, "
        "subject, body, attachments, content_hash, source, created_at) "
        "SELECT ?, ?, ?, ?, ?, COALESCE(MAX(version), 0) + 1, ?, ?, ?, ?, 'agent', ? "
        "FROM drafts WHERE task_id = ? AND recipient_key IN (?, '')",
        (task_id, project_id, recipient_contact_id, recipient_contact_id, name, subject, body,
         json.dumps(attachment_doc_ids), digest, world.now().isoformat(), task_id, recipient_contact_id),
    )
    draft_id = cur.lastrowid
    version = get(draft_id)["version"]
    label = label_for(name, version)
    ledger().execute("UPDATE drafts SET label = ? WHERE id = ?", (label, draft_id))
    filename = f"draft_{task_id}_{recipient_contact_id}_v{version}.txt"
    cms.attach_document(project_id, filename, f"Subject: {subject}\n\n{body}")
    return {"draft_id": draft_id, "label": label, "version": version, "content_hash": digest, "filename": filename}


def get(draft_id: int) -> dict[str, Any] | None:
    rows = ledger().query("SELECT * FROM drafts WHERE id = ?", (draft_id,))
    return rows[0] if rows else None


def for_task(task_id: int) -> list[dict[str, Any]]:
    return ledger().query("SELECT * FROM drafts WHERE task_id = ? ORDER BY recipient_key, version", (task_id,))


def asked(request: dict[str, Any]) -> set[str]:
    """Who an approval request was addressed to (stored comma-separated; empty when inferred)."""
    return {name for name in (request["requested_from"] or "").split(",") if name}


def create_approval_request(task_id: int, draft_ids: list[int], approvers: list[str], message: str,
                            routes: dict[int, tuple[str, str, str]] | None = None,
                            needed: int = 1) -> dict[str, Any]:
    """Post the approval comment (mentions + exact list of drafts) and record what was asked."""
    if isinstance(approvers, str):
        raise TypeError("approvers must be a list of usernames")
    approvers = list(dict.fromkeys(approvers))
    if not approvers or any(not re.fullmatch(r"\w+", name) for name in approvers):
        raise ValueError("approvers must be one or more usernames")
    if not draft_ids:
        raise ValueError("draft_ids is empty")
    if len(draft_ids) > len(CIRCLED):
        raise ValueError(f"at most {len(CIRCLED)} drafts per approval request")
    if len(set(draft_ids)) != len(draft_ids):
        raise ValueError("Each draft may appear only once.")
    drafts = []
    for draft_id in draft_ids:
        d = get(draft_id)
        if d is None or d["task_id"] != task_id:
            raise ValueError(f"draft {draft_id} is not a draft on this task")
        if d["body"] is None:
            raise ValueError(f"draft {draft_id} has no stored content and can't be approved")
        drafts.append(d)

    items = []
    for i, draft in enumerate(drafts):
        entry = f"{CIRCLED[i]} {draft['label']} (draft #{draft['id']})"
        if routes:
            channel, address, _ = routes[draft["id"]]
            docs = {doc["docId"]: doc["filename"] for doc in cms.project(draft["project_id"])["documents"]}
            attachments = ", ".join(f"{docs[doc_id]} ({doc_id})" for doc_id in json.loads(draft["attachments"]))
            entry += f" via {channel} to {address}. Attachments: {attachments or 'none'}."
        items.append(entry)
    names = "|".join(re.escape(name) for name in approvers)
    message = re.sub(rf"^(\s*\+?@(?:{names})\b[\s,:]*)+", "", message.strip())
    with ledger().transaction():
        cur = ledger().execute(
            "INSERT INTO approval_requests (task_id, requested_from, source, created_at) VALUES (?, ?, 'tool', ?)",
            (task_id, ",".join(approvers), world.now().isoformat()),
        )
        request_id = cur.lastrowid
        if routes:
            reply_hint = f'Reply "send request #{request_id}" for all, or "send draft #ID" for one.'
        else:
            reply_hint = 'Reply "send" to approve.' if len(drafts) == 1 else 'Reply "send" to approve all, or say which ones.'
        if needed > 1:
            reply_hint += f" {needed} of you need to approve, each with your own reply."
        mentions = " ".join(f"@{name}" for name in approvers)
        body = "\n".join([f"{mentions} {message}", "", "For approval:", *items, reply_hint])
        comment = cms.post_comment(task_id, body)
        ledger().execute("UPDATE approval_requests SET comment_id = ? WHERE id = ?", (comment["commentId"], request_id))
        for position, draft in enumerate(drafts, start=1):
            channel, address, payload_hash = (routes or {}).get(draft["id"], (None, None, None))
            ledger().execute(
                "INSERT INTO approval_request_drafts "
                "(request_id, draft_id, position, content_hash, channel, destination, payload_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (request_id, draft["id"], position, draft["content_hash"], channel, address, payload_hash),
            )
    return {"approval_request_id": request_id, "comment_id": comment["commentId"],
            "drafts": [{"draft_id": d["id"], "label": d["label"]} for d in drafts]}


def request_for_comment(comment_id: int) -> dict[str, Any] | None:
    rows = ledger().query("SELECT * FROM approval_requests WHERE comment_id = ?", (comment_id,))
    return with_drafts(rows[0]) if rows else None


def with_drafts(request: dict[str, Any]) -> dict[str, Any]:
    request["drafts"] = ledger().query(
        "SELECT d.*, r.position, r.content_hash AS requested_hash, r.channel AS requested_channel, r.destination AS requested_destination, r.payload_hash AS requested_payload_hash FROM approval_request_drafts r "
        "JOIN drafts d ON d.id = r.draft_id WHERE r.request_id = ? ORDER BY r.position",
        (request["id"],),
    )
    return request


def requests_for_task(task_id: int) -> list[dict[str, Any]]:
    rows = ledger().query("SELECT * FROM approval_requests WHERE task_id = ? ORDER BY id", (task_id,))
    return [with_drafts(r) for r in rows]


def approvals_for(draft_id: int) -> list[dict[str, Any]]:
    return ledger().query(
        "SELECT approver, is_task_author, approval_request_id, content_hash, source_comment_id, at, source, confidence "
        "FROM approvals WHERE draft_id = ? ORDER BY source_comment_id",
        (draft_id,),
    )
