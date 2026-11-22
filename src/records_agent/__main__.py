"""CLI.

  uv run python -m records_agent run <taskId> [--fresh]      assign a task to casebot and run it
  uv run python -m records_agent comment <taskId> <author> <text>
  uv run python -m records_agent report <taskId>             what the agent did on a task
  uv run python -m records_agent viewer [--port 8765]        web UI with everything the agent did
  uv run python -m records_agent reset                       delete all local data (db, memory, threads)
  uv run python -m records_agent reset-task <taskId>         forget one task (thread, logs, drafts, CMS writes)
  uv run python -m records_agent memory show <firmId>
  uv run python -m records_agent memory add <firmId> "<text>" [--section rules|learned]
                                                             edit firm memory as firm staff would
"""
from __future__ import annotations

import argparse
import json
import warnings
from datetime import datetime
from pathlib import Path

from records_agent.config import DB_PATH


def _print_messages(router, tid: str) -> None:
    for chunk in router.transcripts.get(tid, []):
        for node, update in (chunk or {}).items():
            for m in (update or {}).get("messages", []) if isinstance(update, dict) else []:
                kind = getattr(m, "type", "?")
                if kind == "ai":
                    if m.content:
                        text = m.content if isinstance(m.content, str) else " ".join(
                            b.get("text", "") for b in m.content if isinstance(b, dict))
                        if text.strip():
                            print(f"\n[agent] {text.strip()}")
                    for tc in getattr(m, "tool_calls", []):
                        print(f"  -> {tc['name']}({json.dumps(tc['args'], default=str)[:300]})")
                elif kind == "tool":
                    print(f"  <- {m.name}: {str(m.content)[:300]}")


def report(task_id: int) -> None:
    from records_agent import cms
    from records_agent.db import ledger

    task = cms.task(task_id)
    print(f"\n===== Action log (task {task_id})")
    for a in ledger().query("SELECT agent, tool, args, at FROM action_log WHERE task_id = ? ORDER BY id", (task_id,)):
        print(f"{a['at']}  {a['agent'] or '':<28} {a['tool']}({a['args'][:200]})")
    print("\n===== Task thread")
    for c in task["comments"]:
        print(f"[{c['createdAt']}] {c['author']}: {c['body']}")
    print(f"isCompleted: {task['isCompleted']}")
    print("\n===== Case notes")
    for n in cms.case_notes(task["projectId"]):
        print(f"[{n['createdAt']}] {n['author']}: {n['body']}")
    print("\n===== Outreach by the agent")
    for o in cms.outreach(task["projectId"]):
        if o["source"] == "agent":
            print(f"{o['at']} {o['channel']} -> {o['to']}: {o['outcome']} | {o['summary']}")


def main() -> None:
    # LangGraph serializes the dataclass run context through a pydantic model typed as None; harmless.
    warnings.filterwarnings("ignore", message="Pydantic serializer warnings")
    parser = argparse.ArgumentParser(prog="records_agent")
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("task_id", type=int)
    run.add_argument("--fresh", action="store_true", help="delete the local database first")
    com = sub.add_parser("comment")
    com.add_argument("task_id", type=int)
    com.add_argument("author")
    com.add_argument("text")
    tick = sub.add_parser("tick", help="advance local simulation time and process due wakeups")
    tick.add_argument("at", help="ISO 8601 timestamp with offset")
    drain = sub.add_parser("drain", help="process queued events")
    drain.add_argument("--retry-failed", action="store_true")
    inbound = sub.add_parser("inbound", help="simulate a receipt already matched to a task and provider")
    inbound.add_argument("task_id", type=int)
    inbound.add_argument("contact_id")
    inbound.add_argument("external_id")
    inbound.add_argument("kind", choices=["acknowledgment", "partial_records", "records_received"])
    inbound.add_argument("summary")
    inbound.add_argument("--document", type=Path, help="optional local text file to attach")
    rep = sub.add_parser("report")
    rep.add_argument("task_id", type=int)
    view = sub.add_parser("viewer")
    view.add_argument("--port", type=int, default=8765)
    sub.add_parser("reset")
    reset_task = sub.add_parser("reset-task")
    reset_task.add_argument("task_id", type=int)
    mem = sub.add_parser("memory")
    mem_sub = mem.add_subparsers(dest="mem_cmd", required=True)
    mem_show = mem_sub.add_parser("show")
    mem_show.add_argument("firm_id")
    mem_add = mem_sub.add_parser("add")
    mem_add.add_argument("firm_id")
    mem_add.add_argument("text")
    mem_add.add_argument("--section", choices=["rules", "learned"], default="rules")
    args = parser.parse_args()

    if args.cmd == "reset" or getattr(args, "fresh", False):
        for suffix in ("", "-wal", "-shm"):
            DB_PATH.with_name(DB_PATH.name + suffix).unlink(missing_ok=True)
        print(f"Deleted {DB_PATH}")
        if args.cmd == "reset":
            return

    if args.cmd == "reset-task":
        from records_agent.agent import checkpointer
        from records_agent.maintenance import reset_task as do_reset

        checkpointer()  # make sure the checkpoint tables exist
        print(f"Reset task {args.task_id}:", do_reset(args.task_id) or "nothing to delete")
        return

    if args.cmd == "memory":
        from records_agent import memory

        memory.seed_firm_memories()
        path = memory.firm_memory_path(args.firm_id)
        if args.mem_cmd == "add":
            memory.add_firm_memory_line(args.firm_id, args.text, args.section)
        print(memory.read_memory_file(path))
        return

    if args.cmd == "viewer":
        from records_agent.viewer.server import serve

        serve(args.port)
        return

    from records_agent import cms, world
    from records_agent.db import ledger
    from records_agent.router import Router, thread_id_for

    clock = ledger().query("SELECT at FROM simulation_clock WHERE id = 1")
    if clock:
        world.set_now(datetime.fromisoformat(clock[0]["at"]))
    router = Router()
    if args.cmd == "tick":
        try:
            value = datetime.fromisoformat(args.at)
        except ValueError:
            parser.error("tick needs an ISO 8601 timestamp with an offset")
        if value.tzinfo is None:
            parser.error("tick needs an ISO 8601 timestamp with an offset")
        with ledger().transaction():
            current = ledger().query("SELECT at FROM simulation_clock WHERE id = 1")
            previous = datetime.fromisoformat(current[0]["at"]) if current else world.now()
            if value < previous:
                parser.error("tick cannot move the simulation clock backwards")
            ledger().execute("INSERT INTO simulation_clock VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET at = excluded.at",
                             (value.isoformat(),))
        world.set_now(value)
        print(f"Queued {router.fire_due_wakeups()} due wake-up(s).")
        return
    if args.cmd == "drain":
        router.drain_queued(retry_failed=args.retry_failed)
        return

    if args.cmd == "report":
        report(args.task_id)
        return

    task = cms.task(args.task_id)
    if task is None:
        parser.error(f"Unknown task {args.task_id}")
    firm_id = cms.project(task["projectId"])["firmId"]
    if args.cmd == "run":
        router.submit(firm_id, args.task_id, "task_assigned", {"noteId": args.task_id})
    elif args.cmd == "comment":
        router.add_comment(firm_id, args.task_id, args.author, args.text)
    else:
        document = args.document.read_text() if args.document else None
        router.receive(firm_id, args.task_id, args.contact_id, args.external_id, args.kind, args.summary, document)
    _print_messages(router, thread_id_for(firm_id, args.task_id))
    report(args.task_id)


if __name__ == "__main__":
    main()
