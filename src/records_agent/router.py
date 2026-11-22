"""Event router: turns events into messages on the right agent thread.

One thread per task (thread_id = "<firmId>:<taskId>"), one run at a time per thread.
Events that arrive during a run wait in the queue, unless they could change what the
agent is doing right now, in which case the run is interrupted at the next step and the
agent gets the new event straight away.
"""
from __future__ import annotations

import fcntl
import json
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from records_agent import cms, thread_sync, tracing, world
from records_agent.agent import build_agent, checkpointer
from records_agent.context import TaskContext
from records_agent.db import ledger

EventType = Literal["task_assigned", "comment", "inbound", "wakeup"]


def thread_id_for(firm_id: str, task_id: int) -> str:
    return f"{firm_id}:{task_id}"


@dataclass
class Worker:
    future: Future[None]
    interrupt: threading.Event
    accepting: bool = True


class Router:
    def __init__(self) -> None:
        self._workers: dict[str, Worker] = {}
        self._lock = threading.Lock()
        self.transcripts: dict[str, list[Any]] = {}

    def _validate_task(self, firm_id: str, task_id: int) -> dict:
        task = cms.task(task_id)
        if not task or cms.project(task["projectId"])["firmId"] != firm_id:
            raise ValueError("Task does not belong to this firm.")
        return task

    def _enqueue(self, firm_id: str, task_id: int, event_type: EventType, payload: dict) -> None:
        ledger().execute(
            "INSERT INTO events (thread_id, firm_id, task_id, type, payload, at) VALUES (?, ?, ?, ?, ?, ?)",
            (thread_id_for(firm_id, task_id), firm_id, task_id, event_type,
             json.dumps(payload, default=str), world.now().isoformat()),
        )

    def _start(self, firm_id: str, task_id: int, *, interrupt: bool = False, background: bool = False) -> None:
        tid = thread_id_for(firm_id, task_id)
        with self._lock:
            worker = self._workers.get(tid)
            if worker and worker.accepting:
                if interrupt:
                    worker.interrupt.set()
            else:
                worker = Worker(Future(), threading.Event())
                self._workers[tid] = worker
                threading.Thread(target=self._work, args=(firm_id, task_id, worker)).start()
        if not background:
            worker.future.result()

    def submit(self, firm_id: str, task_id: int, type: EventType, payload: dict[str, Any] | None = None,
               background: bool = False) -> None:
        self._validate_task(firm_id, task_id)
        self._enqueue(firm_id, task_id, type, payload or {})
        self._start(firm_id, task_id, interrupt=type in {"comment", "inbound"}, background=background)

    def add_comment(self, firm_id: str, task_id: int, author: str, body: str, background: bool = False) -> None:
        self._validate_task(firm_id, task_id)
        if author not in {s["username"] for s in cms.firm(firm_id)["staff"]}:
            raise ValueError("The simulated commenter must be a staff member of this firm.")
        with ledger().transaction():
            comment = cms.post_comment(task_id, body, author=author)
            self._enqueue(firm_id, task_id, "comment", {**comment, "author": author, "body": body})
        self._start(firm_id, task_id, interrupt=True, background=background)

    def receive(self, firm_id: str, task_id: int, contact_id: str, external_id: str,
                kind: Literal["acknowledgment", "partial_records", "records_received"], summary: str,
                document: str | None = None, background: bool = False) -> bool:
        """Record a simulated inbound event explicitly correlated to its task and provider."""
        task = self._validate_task(firm_id, task_id)
        project = cms.project(task["projectId"])
        if contact_id not in {c["personId"] for c in project["contacts"]}:
            raise ValueError("Inbound provider is not linked to this case.")
        if not external_id.strip() or kind not in {"acknowledgment", "partial_records", "records_received"}:
            raise ValueError("Supply a distinct receipt ID and a supported receipt kind.")
        db = ledger()
        with db.transaction():
            existing = db.query("SELECT * FROM inbound_receipts WHERE external_id = ?", (external_id,))
            if existing:
                receipt = existing[0]
                if (receipt["task_id"], receipt["contact_id"], receipt["kind"], receipt["summary"]) != (
                        task_id, contact_id, kind, summary):
                    raise ValueError("This receipt ID is already in use for a different inbound event.")
                return False
            doc = cms.attach_document(project["projectId"], f"inbound_{external_id}.txt", document) if document else None
            doc_id = doc["docId"] if doc else None
            db.execute(
                "INSERT INTO inbound_receipts VALUES (?, ?, ?, ?, ?, ?, ?)",
                (external_id, task_id, contact_id, kind, summary, doc_id, world.now().isoformat()),
            )
            self._enqueue(firm_id, task_id, "inbound",
                          {"id": external_id, "contact_id": contact_id, "kind": kind,
                           "summary": summary, "doc_id": doc_id})
        self._start(firm_id, task_id, interrupt=True, background=background)
        return True

    def fire_due_wakeups(self) -> int:
        db = ledger()
        with db.transaction():
            due = [w for w in db.query("SELECT * FROM wakeups WHERE status = 'pending'")
                   if datetime.fromisoformat(w["due_at"]) <= world.now()]
            for w in due:
                db.execute("UPDATE wakeups SET status = 'fired' WHERE id = ?", (w["id"],))
                self._enqueue(w["firm_id"], w["task_id"], "wakeup",
                              {"wakeup_id": w["id"], "reason": w["reason"], "due_at": w["due_at"]})
        self.drain_queued()
        return len(due)

    def drain_queued(self, *, retry_failed: bool = False) -> None:
        db = ledger()
        if retry_failed:
            db.execute("UPDATE events SET status = 'queued' WHERE status = 'failed'")
        rows = db.query("SELECT DISTINCT firm_id, task_id FROM events WHERE status = 'queued'")
        for row in rows:
            self._start(row["firm_id"], row["task_id"], background=True)
        self.wait()

    def wait(self) -> None:
        with self._lock:
            workers = list(self._workers.values())
        errors = []
        for worker in workers:
            try:
                worker.future.result()
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise ExceptionGroup("One or more agent threads failed", errors)

    def _work(self, firm_id: str, task_id: int, worker: Worker) -> None:
        # Closing the file releases the lock on exit, including when the process crashes.
        db = ledger()
        lock_dir = db.path.with_name(f"{db.path.name}.locks")
        try:
            lock_dir.mkdir(exist_ok=True)
            with (lock_dir / f"{task_id}.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self._drain(firm_id, task_id, worker)
        except Exception as exc:
            with self._lock:
                worker.accepting = False
            worker.future.set_exception(exc)
        else:
            worker.future.set_result(None)

    def _drain(self, firm_id: str, task_id: int, worker: Worker) -> None:
        tid = thread_id_for(firm_id, task_id)
        interrupted = False
        while True:
            with self._lock:
                events = ledger().query(
                    "SELECT * FROM events WHERE thread_id = ? AND status IN ('queued','failed') ORDER BY id", (tid,),
                )
                if any(e["status"] == "failed" for e in events):
                    worker.accepting = False
                    raise RuntimeError(f"Thread {tid} has a failed event. Retry it with drain --retry-failed.")
                if not events:
                    worker.accepting = False
                    return
                worker.interrupt.clear()
            ids = tuple(e["id"] for e in events)
            placeholders = ",".join("?" for _ in ids)
            try:
                interrupted = self._run(firm_id, task_id, events, interrupted, worker.interrupt)
            except Exception:
                ledger().execute(f"UPDATE events SET status = 'failed' WHERE id IN ({placeholders})", ids)
                raise
            if not interrupted:
                ledger().execute(
                    f"UPDATE events SET status = 'delivered', delivered_at = ? WHERE id IN ({placeholders})",
                    (world.now().isoformat(), *ids),
                )

    def _run(self, firm_id: str, task_id: int, events: list[dict[str, Any]], after_interrupt: bool,
             interrupt: threading.Event) -> bool:
        tid = thread_id_for(firm_id, task_id)
        project_id = self._validate_task(firm_id, task_id)["projectId"]
        config = {"configurable": {"thread_id": tid}, "recursion_limit": 150}
        ids = [e["id"] for e in events]
        run = tracing.start_run(tid, firm_id, task_id, "", ids)
        try:
            first = checkpointer().get_tuple(config) is None
            recorded = thread_sync.sync_thread_records(task_id)
            text = (self._first_message(firm_id, task_id, events, recorded) if first
                    else self._event_message(firm_id, events))
            if after_interrupt:
                text = ("A new event interrupted the previous run. Check the durable tools for actions already taken.\n\n"
                        + text)
            tracing.set_run_input(run, text)
            agent = build_agent(firm_id)
            ctx = TaskContext(firm_id, project_id, task_id, tid, tuple(ids))
            log = self.transcripts.setdefault(tid, [])
            stream = agent.stream({"messages": [{"role": "user", "content": text}], "skills_metadata": None},
                                  config, context=ctx, stream_mode="updates")
            try:
                for chunk in stream:
                    log.append(chunk)
                    if interrupt.is_set():
                        break
            finally:
                stream.close()
            if interrupt.is_set():
                tracing.end_run(run, "interrupted")
                return True
        except Exception as e:
            tracing.end_run(run, "error", f"{type(e).__name__}: {e}")
            raise
        tracing.end_run(run, "completed")
        return False

    # --- messages ---------------------------------------------------------------------

    def _now_line(self, firm_id: str) -> str:
        tz = cms.firm(firm_id)["timezone"]
        return f"Now: {world.local_now(tz).strftime('%A %Y-%m-%d %H:%M')} ({tz}); {world.now().isoformat()} UTC"

    def _first_message(self, firm_id: str, task_id: int, events: list[dict[str, Any]], backfilled: list[str]) -> str:
        task = cms.task(task_id)
        project = cms.project_view(task["projectId"])
        linked = [c["personId"] for c in project["contacts"]]
        addresses = {a for pid in linked for a in cms.contact_addresses(pid)}
        history = [o for o in cms.outreach() if o["project_id"] == project["projectId"] or o["to"] in addresses]
        parts = [
            self._now_line(firm_id),
            f"A task in {cms.firm(firm_id)['name']}'s system is assigned to you.",
            f"## Task\n{json.dumps(task, indent=1)}",
            f"## Case\n{json.dumps(project, indent=1)}",
            f"## Inbound receipts\n{json.dumps(cms.inbound_receipts(task_id), indent=1)}",
            f"## Past outreach on this case or to its contacts\n{json.dumps(history, indent=1) if history else 'None.'}",
        ]
        if backfilled:
            parts.append("## From the thread, before your records began\n" + "\n".join(f"- {b}" for b in backfilled))
        later = [e for e in events if e["type"] != "task_assigned"]
        if later:
            parts.append(self._event_message(firm_id, later, with_time=False))
        return "\n\n".join(parts)

    def _event_message(self, firm_id: str, events: list[dict[str, Any]], with_time: bool = True) -> str:
        lines = [self._now_line(firm_id)] if with_time else []
        lines.append("New on this task:")
        for e in events:
            lines.append(f"- [{e['type']} at {e['at']}] {e['payload']}")
        return "\n".join(lines)
