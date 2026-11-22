"""Local log viewer: a small JSON API over the SQLite ledger plus a single-page UI.

  uv run python -m records_agent viewer [--port 8765]
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from records_agent import cms, drafts, memory, world
from records_agent.db import ledger

INDEX = Path(__file__).with_name("index.html")


def _loads(value: str | None) -> Any:
    if value is None:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _started_at(row: dict[str, Any]) -> str:
    """Rows are logged when they finish; order the timeline by when they started."""
    end = datetime.fromisoformat(row["logged_at"])
    return (end - timedelta(milliseconds=row.get("duration_ms") or 0)).isoformat(timespec="milliseconds")


def threads() -> list[dict[str, Any]]:
    rows = ledger().query(
        "SELECT thread_id, firm_id, task_id, COUNT(*) AS runs, MAX(started_at) AS last_run, "
        "SUM(status = 'running') AS running, SUM(status = 'error') AS errors FROM runs GROUP BY thread_id "
        "ORDER BY last_run DESC"
    )
    for r in rows:
        tid = r["thread_id"]
        task = cms.task(r["task_id"]) or {}
        r["task_body"] = task.get("body")
        r["firm_name"] = cms.firm(r["firm_id"])["name"]
        r["project_name"] = (cms.project(task.get("projectId")) or {}).get("projectName")
        stats = ledger().query(
            "SELECT COUNT(*) AS model_calls, SUM(input_tokens) AS tin, SUM(output_tokens) AS tout "
            "FROM model_calls WHERE thread_id = ?", (tid,))[0]
        r.update(stats)
        r["tool_calls"] = ledger().query("SELECT COUNT(*) AS n FROM action_log WHERE thread_id = ?", (tid,))[0]["n"]
        r["outbound"] = ledger().query("SELECT COUNT(*) AS n FROM world_log WHERE thread_id = ?", (tid,))[0]["n"]
    return rows


def thread_detail(thread_id: str) -> dict[str, Any]:
    firm_id, task_id = thread_id.split(":")
    task_id = int(task_id)
    task = cms.task(task_id)
    if not task:
        raise ValueError("Unknown task")
    project = cms.project_view(task["projectId"])
    if project["firmId"] != firm_id:
        raise ValueError("Task does not belong to this firm")

    runs = ledger().query("SELECT * FROM runs WHERE thread_id = ? ORDER BY id", (thread_id,))
    seen_notices: set[str] = set()
    for run in runs:
        items: list[dict[str, Any]] = []
        for m in ledger().query("SELECT * FROM model_calls WHERE run_id = ? ORDER BY id", (run["id"],)):
            inputs = _loads(m["input_messages"]) or []
            start = _started_at(m)
            # A memory-change notice the thread hasn't shown before: surface it as its own step.
            for msg in inputs:
                text = msg.get("content") if isinstance(msg.get("content"), str) else ""
                if text.startswith("[Notice] Firm memory") and text not in seen_notices:
                    seen_notices.add(text)
                    diff = text.split("```diff", 1)[-1].rsplit("```", 1)[0].strip("\n")
                    items.append({"kind": "memory", "id": m["id"], "start": start, "agent": m["agent"],
                                  "before_model_call": m["id"], "diff": diff})
            items.append({"kind": "model", "start": start, **m, "input_messages": inputs,
                          "tools": _loads(m["tools"]), "output": _loads(m["output"])})
        for a in ledger().query("SELECT * FROM action_log WHERE run_id = ?", (run["id"],)):
            items.append({"kind": "tool", "start": _started_at(a), **a, "args": _loads(a["args"]),
                          "result": _loads(a["result"])})
        for w in ledger().query("SELECT * FROM world_log WHERE run_id = ?", (run["id"],)):
            items.append({"kind": "world", "start": w["logged_at"], **w, "request": _loads(w["request"]),
                          "response": _loads(w["response"])})
        items.sort(key=lambda i: (i["start"], {"memory": 0, "model": 1, "tool": 2, "world": 3}[i["kind"]]))
        run["items"] = items
        run["event_ids"] = _loads(run["event_ids"])

    task_drafts = drafts.for_task(task_id)
    for d in task_drafts:
        d["approvals"] = drafts.approvals_for(d["id"])
        d["attachments"] = _loads(d["attachments"])
    return {
        "thread_id": thread_id,
        "firm": cms.firm(firm_id),
        "task": task,
        "project": project,
        "runs": runs,
        "drafts": task_drafts,
        "approval_requests": drafts.requests_for_task(task_id),
        "events": [{**e, "payload": _loads(e["payload"])} for e in
                   ledger().query("SELECT * FROM events WHERE thread_id = ? ORDER BY id", (thread_id,))],
        "wakeups": ledger().query("SELECT * FROM wakeups WHERE thread_id = ? ORDER BY id", (thread_id,)),
        "signals": {r["comment_id"]: {**r, "decisions": _loads(r["decisions"])} for r in
                    ledger().query("SELECT * FROM thread_signals WHERE note_id = ?", (task_id,))},
        "outreach": cms.outreach(task["projectId"]),
        "inbound": cms.inbound_receipts(task_id),
        "world": [{**w, "request": _loads(w["request"]), "response": _loads(w["response"])} for w in
                  ledger().query("SELECT * FROM world_log WHERE thread_id = ? ORDER BY id", (thread_id,))],
    }


def memory_view() -> dict[str, Any]:
    files = [
        {"path": "/memories" + item.key, "content": item.value.get("content"),
         "updated_at": item.updated_at.isoformat() if item.updated_at else None}
        for item in memory.store().search(memory.MEMORY_NAMESPACE, limit=1000)
    ]
    files.sort(key=lambda f: f["path"])
    changes = ledger().query("SELECT * FROM memory_changes ORDER BY id DESC")
    return {"files": files, "changes": changes}


def overview() -> dict[str, Any]:
    clock = ledger().query("SELECT at FROM simulation_clock WHERE id = 1")
    return {"sim_now": clock[0]["at"] if clock else world.now().isoformat(), "threads": threads()}


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value: Any) -> None:
        self._send(200, json.dumps(value, default=str).encode(), "application/json")

    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        q = parse_qs(url.query)
        try:
            if url.path == "/":
                self._send(200, INDEX.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/overview":
                self._json(overview())
            elif url.path == "/api/thread":
                self._json(thread_detail(q["id"][0]))
            elif url.path == "/api/memory":
                self._json(memory_view())
            else:
                self._send(404, b"not found", "text/plain")
        except Exception as e:  # surface errors in the UI instead of a dropped connection
            self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode(), "application/json")

    def log_message(self, *args: Any) -> None:
        pass


def serve(port: int = 8765) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Log viewer: http://127.0.0.1:{port}")
    server.serve_forever()
