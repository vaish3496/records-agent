"""Read and write the firm's case-management system (Filevine-shaped).

Seed data comes from data/*.json; changes made during the simulation live in the ledger.
Writes also go through the world stub so they show up in WORLD.log.
"""
from __future__ import annotations

import json
from datetime import datetime
from functools import cache
from typing import Any

from records_agent import world
from records_agent.config import DATA_DIR, POLICY_DIR, SCENARIO_DATA_DIR, SCENARIO_DOCUMENTS_DIR
from records_agent.db import ledger


def _current_thread() -> str | None:
    from records_agent.tracing import current_run

    return (current_run.get() or {}).get("thread_id")

AGENT_USERNAME = "casebot"


# Records in data/scenarios/<name>.json extend the provided data without editing it: a record
# whose id matches a provided one adds fields to it; any other record is appended.
_ID_KEYS = {"firms": "firmId", "contacts": "personId", "projects": "projectId", "tasks": "noteId", "activity": "id"}


@cache
def _seed(name: str) -> list[dict[str, Any]]:
    records = json.loads((DATA_DIR / f"{name}.json").read_text())[name]
    extra = SCENARIO_DATA_DIR / f"{name}.json"
    if not extra.exists():
        return records
    key = _ID_KEYS[name]
    merged = {r[key]: dict(r) for r in records}
    for r in json.loads(extra.read_text())[name]:
        merged[r[key]] = {**merged.get(r[key], {}), **r}
    return list(merged.values())


def firms() -> list[dict[str, Any]]:
    return _seed("firms")


def firm(firm_id: str) -> dict[str, Any]:
    return next(f for f in firms() if f["firmId"] == firm_id)


def execution_policy(firm_id: str) -> dict:
    """Read the firm's enforced execution settings fresh on every call (people edit this file)."""
    data = json.loads((POLICY_DIR / f"{firm_id}.json").read_text())
    return {k: v for k, v in data.items() if not k.startswith("_")}


def contact(person_id: str) -> dict[str, Any] | None:
    return next((c for c in _seed("contacts") if c["personId"] == person_id), None)


def search_contacts(query: str) -> list[dict[str, Any]]:
    q = query.lower()
    return [c for c in _seed("contacts") if q in json.dumps(c).lower()]


def project(project_id: int) -> dict[str, Any] | None:
    p = next((p for p in _seed("projects") if p["projectId"] == project_id), None)
    if p is None:
        return None
    p = json.loads(json.dumps(p))
    extra = ledger().query(
        "SELECT doc_id, filename, uploaded_at FROM cms_documents WHERE project_id = ? ORDER BY uploaded_at",
        (project_id,),
    )
    p["documents"] += [{"docId": d["doc_id"], "filename": d["filename"], "uploadedAt": d["uploaded_at"]} for d in extra]
    return p


def project_view(project_id: int) -> dict[str, Any] | None:
    """A project with its client, team and linked contacts expanded."""
    p = project(project_id)
    if p is None:
        return None
    staff = {s["username"]: s for s in firm(p["firmId"])["staff"]}
    p["client"] = contact(p["client"])
    p["team"] = [{**staff.get(m["username"], {}), **m} for m in p["team"]]
    p["contacts"] = [{**link, "contact": contact(link["personId"])} for link in p["contacts"]]
    p["notes"] = case_notes(project_id)
    return p


def task(note_id: int) -> dict[str, Any] | None:
    t = next((t for t in _seed("tasks") if t["noteId"] == note_id), None)
    if t is None:
        return None
    t = json.loads(json.dumps(t))
    rows = ledger().query(
        "SELECT comment_id, author, body, created_at FROM cms_comments WHERE note_id = ? ORDER BY created_at, comment_id",
        (note_id,),
    )
    t["comments"] += [
        {"commentId": r["comment_id"], "author": r["author"], "createdAt": r["created_at"], "body": r["body"]}
        for r in rows
    ]
    t["comments"].sort(key=lambda c: (datetime.fromisoformat(c["createdAt"]), c["commentId"]))
    done = ledger().query("SELECT completed_by, at FROM cms_task_completions WHERE note_id = ?", (note_id,))
    if done:
        t["isCompleted"] = True
        t["completedBy"], t["completedAt"] = done[0]["completed_by"], done[0]["at"]
    return t


def tasks() -> list[dict[str, Any]]:
    return [task(t["noteId"]) for t in _seed("tasks")]


def case_notes(project_id: int) -> list[dict[str, Any]]:
    rows = ledger().query(
        "SELECT note_id, author, body, created_at FROM cms_notes WHERE project_id = ? ORDER BY created_at",
        (project_id,),
    )
    return [{"noteId": r["note_id"], "author": r["author"], "createdAt": r["created_at"], "body": r["body"]} for r in rows]


def outreach(project_id: int | None = None, to: str | None = None) -> list[dict[str, Any]]:
    sql, params = 'SELECT id, project_id, channel, "to", at, outcome, summary, source FROM outreach WHERE 1=1', []
    if project_id is not None:
        sql, params = sql + " AND project_id = ?", params + [project_id]
    if to is not None:
        sql, params = sql + ' AND "to" = ?', params + [to]
    return sorted(ledger().query(sql, tuple(params)), key=lambda row: datetime.fromisoformat(row["at"]))


def contact_addresses(person_id: str) -> list[str]:
    c = contact(person_id) or {}
    return [x["number"] for x in c.get("phones", []) + c.get("faxes", [])] + [e["address"] for e in c.get("emails", [])]


# --- writes ---------------------------------------------------------------------------

def _next_id(table: str, column: str, floor: int) -> int:
    row = ledger().query(f"SELECT MAX({column}) AS m FROM {table}")
    return max(floor, (row[0]["m"] or 0) + 1)


def _max_suffix(table: str, column: str, prefix: str) -> int:
    """Highest N among ids like '<prefix>N' (count-based ids collide after rows are deleted)."""
    row = ledger().query(
        f"SELECT MAX(CAST(substr({column}, ?) AS INTEGER)) AS m FROM {table} WHERE {column} LIKE ?",
        (len(prefix) + 1, prefix + "%"),
    )
    return row[0]["m"] or 0


def post_comment(note_id: int, body: str, author: str = AGENT_USERNAME) -> dict[str, Any]:
    seed_max = max((c["commentId"] for t in _seed("tasks") for c in t["comments"]), default=0)
    at = world.now().isoformat()
    with ledger().transaction():
        comment_id = _next_id("cms_comments", "comment_id", seed_max + 1)
        ledger().execute(
            "INSERT INTO cms_comments (comment_id, note_id, author, body, created_at) VALUES (?, ?, ?, ?, ?)",
            (comment_id, note_id, author, body, at),
        )
    if author == AGENT_USERNAME:
        world.stub.post_comment(note_id, body)
    return {"commentId": comment_id, "noteId": note_id, "createdAt": at}


def post_note(project_id: int, body: str, author: str = AGENT_USERNAME) -> dict[str, Any]:
    at = world.now().isoformat()
    with ledger().transaction():
        note_id = _next_id("cms_notes", "note_id", 950000)
        ledger().execute(
            "INSERT INTO cms_notes (note_id, project_id, author, body, created_at, thread_id) VALUES (?, ?, ?, ?, ?, ?)",
            (note_id, project_id, author, body, at, _current_thread()),
        )
    world.stub.post_note(project_id, body)
    return {"noteId": note_id, "projectId": project_id, "createdAt": at}


def document_text(project_id: int, doc_id: str) -> str | None:
    """Text of a document on this case, or None when its contents aren't available. Documents
    added here keep their content in the ledger; seeded ones may have a file in
    data/scenarios/documents/<docId>.pdf or .txt."""
    rows = ledger().query("SELECT content FROM cms_documents WHERE doc_id = ? AND project_id = ?",
                          (doc_id, project_id))
    if rows and rows[0]["content"] is not None:
        return rows[0]["content"]
    text_file = SCENARIO_DOCUMENTS_DIR / f"{doc_id}.txt"
    if text_file.exists():
        return text_file.read_text()
    pdf_file = SCENARIO_DOCUMENTS_DIR / f"{doc_id}.pdf"
    if pdf_file.exists():
        from pypdf import PdfReader

        return "\n\n".join(page.extract_text() or "" for page in PdfReader(pdf_file).pages).strip()
    return None


def attach_document(project_id: int, filename: str, content: str) -> dict[str, Any]:
    at = world.now().isoformat()
    with ledger().transaction():
        doc_id = f"d-gen-{_max_suffix('cms_documents', 'doc_id', 'd-gen-') + 1}"
        ledger().execute(
            "INSERT INTO cms_documents (doc_id, project_id, filename, content, uploaded_at, thread_id) VALUES (?, ?, ?, ?, ?, ?)",
            (doc_id, project_id, filename, content, at, _current_thread()),
        )
    world.stub.attach_document(project_id, filename, content)
    return {"docId": doc_id, "filename": filename, "uploadedAt": at}


def complete_task(note_id: int) -> dict[str, Any]:
    at = world.now().isoformat()
    ledger().execute(
        "INSERT OR REPLACE INTO cms_task_completions (note_id, completed_by, at) VALUES (?, ?, ?)",
        (note_id, AGENT_USERNAME, at),
    )
    world.stub.complete_task(note_id)
    return {"noteId": note_id, "isCompleted": True, "at": at}


def record_outreach(project_id: int, channel: str, to: str, outcome: str | None, summary: str) -> str:
    with ledger().transaction():
        oid = f"agent-{_max_suffix('outreach', 'id', 'agent-') + 1}"
        ledger().execute(
            'INSERT INTO outreach (id, project_id, channel, "to", at, outcome, summary, source, thread_id) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (oid, project_id, channel, to, world.now().isoformat(), outcome, summary, "agent", _current_thread()),
        )
    return oid


def inbound_receipts(task_id: int) -> list[dict[str, Any]]:
    return ledger().query("SELECT * FROM inbound_receipts WHERE task_id = ? ORDER BY at", (task_id,))
