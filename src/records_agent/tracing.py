"""Tracing for the log viewer: runs, model calls, tool calls and outside-world calls.

Model calls are logged by a callback on the chat model (so the exact final prompt is
captured, after every middleware has added its part); tool calls by middleware.

The router sets the current run in a context variable; LangGraph copies context
variables into the threads it runs tools in, so subagents' calls are attributed too.
"""
from __future__ import annotations

import contextvars
import itertools
import json
import time
from datetime import datetime, timezone
from typing import Any

from uuid import UUID

from langchain.agents.middleware import wrap_tool_call
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage, ToolMessage, messages_to_dict

from records_agent import world
from records_agent.db import ledger

current_run: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("current_run", default=None)


def wall_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _dump(value: Any) -> str:
    return json.dumps(value, default=str, ensure_ascii=False)


def _agent_name(runtime: Any) -> str | None:
    config = getattr(runtime, "config", None) or {}
    return (config.get("metadata") or {}).get("lc_agent_name")


# --- runs -----------------------------------------------------------------------------

def start_run(thread_id: str, firm_id: str, task_id: int, input_text: str, event_ids: list[int]) -> dict[str, Any]:
    cur = ledger().execute(
        "INSERT INTO runs (thread_id, firm_id, task_id, input, event_ids, sim_time, started_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (thread_id, firm_id, task_id, input_text, _dump(event_ids), world.now().isoformat(), wall_now()),
    )
    run = {"run_id": cur.lastrowid, "thread_id": thread_id}
    current_run.set(run)
    return run


def set_run_input(run: dict[str, Any], input_text: str) -> None:
    ledger().execute("UPDATE runs SET input = ? WHERE id = ?", (input_text, run["run_id"]))


def end_run(run: dict[str, Any], status: str, error: str | None = None) -> None:
    ledger().execute("UPDATE runs SET ended_at = ?, status = ?, error = ? WHERE id = ?",
                     (wall_now(), status, error, run["run_id"]))
    current_run.set(None)


# --- middleware -----------------------------------------------------------------------

def _serialize_messages(messages: list[BaseMessage]) -> list[dict[str, Any]]:
    out = []
    for m in messages_to_dict(messages):
        data = m.get("data", {})
        out.append({k: v for k, v in {
            "type": m.get("type"),
            "name": data.get("name"),
            "content": data.get("content"),
            "tool_calls": data.get("tool_calls") or None,
            "tool_call_id": data.get("tool_call_id"),
        }.items() if v not in (None, "", [])})
    return out


class ModelTrace(BaseCallbackHandler):
    """Logs every chat-model call with the exact messages sent and the response received."""

    def __init__(self, default_agent: str | None = None) -> None:
        self.default_agent = default_agent
        self._pending: dict[UUID, dict[str, Any]] = {}

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, invocation_params=None, **kwargs):
        msgs = messages[0] if messages else []
        system = next((m.content for m in msgs if m.type == "system"), None)
        params = invocation_params or kwargs.get("invocation_params") or {}
        tools = [t.get("function", t).get("name") for t in params.get("tools", []) if isinstance(t, dict)]
        self._pending[run_id] = {
            "run": current_run.get() or {},
            "agent": self.default_agent or (metadata or {}).get("lc_agent_name"),
            "model": params.get("model") or params.get("model_name"),
            "system": system if isinstance(system, str) else _dump(system),
            "input": _serialize_messages([m for m in msgs if m.type != "system"]),
            "tools": tools,
            "started": time.perf_counter(),
        }

    def on_llm_end(self, response, *, run_id, **kwargs):
        gen = response.generations[0][0] if response.generations and response.generations[0] else None
        message = getattr(gen, "message", None)
        usage = getattr(message, "usage_metadata", None) or {}
        self._write(run_id, _serialize_messages([message]) if message else [], usage, None)

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._write(run_id, [], {}, f"{type(error).__name__}: {error}")

    def _write(self, run_id: UUID, output: list[dict[str, Any]], usage: dict[str, Any], error: str | None) -> None:
        p = self._pending.pop(run_id, None)
        if p is None:
            return
        ledger().execute(
            "INSERT INTO model_calls (run_id, thread_id, agent, model, system_prompt, input_messages, tools, output, "
            "input_tokens, output_tokens, error, logged_at, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (p["run"].get("run_id"), p["run"].get("thread_id"), p["agent"], p["model"], p["system"],
             _dump(p["input"]), _dump(p["tools"]), _dump(output), usage.get("input_tokens"),
             usage.get("output_tokens"), error, wall_now(), int((time.perf_counter() - p["started"]) * 1000)),
        )


@wrap_tool_call(name="ActionLog")
def action_log(request, handler):
    """Record every tool call and its result. This is what evals check."""
    run = current_run.get() or {}
    ctx = getattr(request.runtime, "context", None)
    started, status, content = time.perf_counter(), "ok", None
    try:
        result = handler(request)
        content = getattr(result, "content", result)
        if getattr(result, "status", None) == "error":
            status = "error"
        return result
    except Exception as e:
        # Hand the failure back to the agent as a tool error so it can recover, instead of
        # killing the whole run.
        status, content = "error", f"{type(e).__name__}: {e}"
        return ToolMessage(content=f"Tool failed: {content}", tool_call_id=request.tool_call.get("id"),
                           name=request.tool_call["name"], status="error")
    finally:
        ledger().execute(
            "INSERT INTO action_log (run_id, thread_id, firm_id, task_id, agent, tool, tool_call_id, args, result, status, "
            "at, logged_at, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run.get("run_id"), run.get("thread_id") or getattr(ctx, "thread_id", None),
             getattr(ctx, "firm_id", None), getattr(ctx, "task_id", None), _agent_name(request.runtime),
             request.tool_call["name"], request.tool_call.get("id"), _dump(request.tool_call["args"]),
             content if isinstance(content, str) else _dump(content), status,
             world.now().isoformat(), wall_now(), int((time.perf_counter() - started) * 1000)),
        )


# --- outside world --------------------------------------------------------------------

def install_world_log() -> None:
    """Persist every call to the stub world (fax, email, call, CMS writes) with its result."""
    original = world.WORLD._record.__func__
    if getattr(world.WORLD, "_traced", False):
        return

    def _record(self, action: str, **kwargs: Any) -> dict[str, Any]:
        entry = original(self, action, **kwargs)
        run = current_run.get() or {}
        ledger().execute(
            "INSERT INTO world_log (run_id, thread_id, world_id, action, request, response, sim_time, logged_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run.get("run_id"), run.get("thread_id"), entry["id"], action, _dump(kwargs), _dump(entry),
             entry["at"], wall_now()),
        )
        return entry

    world.WORLD._record = _record.__get__(world.WORLD)
    world.WORLD._traced = True
    # The stub numbers results from 1000 in every process; continue after what's already logged
    # so fax/email/call ids stay unique across CLI runs.
    last = ledger().query("SELECT MAX(world_id) AS m FROM world_log")[0]["m"]
    world.stub._ids = itertools.count(max(1000, (last or 0) + 1))
