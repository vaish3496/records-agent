"""Agent memory: a persistent SQLite store mounted at /memories/, skills on disk at /skills/.

Layout (all under /memories/):
  firms/<firmId>/AGENTS.md         firm rules + learned preferences (always loaded, curator-gated)
  providers/<contactId>.md         facts learned about a provider, shared across firms
  cases/<projectId>.md             notes about a case, across its tasks
"""
from __future__ import annotations

import difflib
import json
import sqlite3
from typing import Annotated, NotRequired

from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend, StoreBackend
from deepagents.middleware.memory import MemoryMiddleware, MemoryState
from langchain.agents.middleware.types import PrivateStateAttr
from langchain_core.messages import HumanMessage
from langgraph.store.sqlite import SqliteStore

from records_agent import cms, policy
from records_agent.config import DB_PATH, SKILLS_DIR

MEMORY_NAMESPACE = ("records_agent", "memories")

FIRM_RULES_HEADING = "## Firm rules"
LEARNED_HEADING = "## Learned preferences"

_store: SqliteStore | None = None


def store() -> SqliteStore:
    global _store
    if _store is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
        _store = SqliteStore(conn)
        _store.setup()
    return _store


def memory_backend() -> StoreBackend:
    """The /memories/ filesystem, addressed without the /memories prefix."""
    return StoreBackend(store=store(), namespace=lambda _rt: MEMORY_NAMESPACE)


def agent_backend() -> CompositeBackend:
    return CompositeBackend(
        default=StateBackend(),
        routes={
            "/memories/": memory_backend(),
            "/skills/": FilesystemBackend(root_dir=SKILLS_DIR, virtual_mode=True),
        },
    )


def firm_memory_path(firm_id: str) -> str:
    return f"/memories/firms/{firm_id}/AGENTS.md"


def initial_firm_memory(firm_id: str) -> str:
    """First version of a firm's memory, written by us from what the firm told us."""
    f = cms.firm(firm_id)
    rules = "\n".join(f"- {line}" for line in f["howTheyWork"])
    staff = "\n".join(
        f"- {s['username']}: {s['fullName']}, {s['role']}"
        + (f" (supports {s['supportsAttorney']})" if s.get("supportsAttorney") else "")
        for s in f["staff"]
    )
    return (
        f"# {f['name']}\n\n"
        f"Time zone: {f['timezone']}\n\n"
        f"### Staff\n{staff}\n\n"
        f"{FIRM_RULES_HEADING}\n"
        f"<!-- What the firm told us. Only humans edit this section. -->\n{rules}\n\n"
        f"{LEARNED_HEADING}\n"
        f"<!-- Added by casebot through the memory curator. -->\n"
    )


def read_memory_file(path: str) -> str | None:
    """Read a /memories/... file outside of an agent run."""
    key = path.removeprefix("/memories")
    item = store().get(MEMORY_NAMESPACE, key)
    return None if item is None else item.value["content"]


def write_memory_file(path: str, content: str) -> None:
    memory_backend().write(path.removeprefix("/memories"), content)


def seed_firm_memories() -> None:
    for f in cms.firms():
        path = firm_memory_path(f["firmId"])
        if read_memory_file(path) is None:
            write_memory_file(path, initial_firm_memory(f["firmId"]))


def add_firm_memory_line(firm_id: str, text: str, section: str = "rules") -> None:
    """Append a bullet to a section of a firm's memory (as firm staff editing it would)."""
    path = firm_memory_path(firm_id)
    content = read_memory_file(path) or initial_firm_memory(firm_id)
    heading = FIRM_RULES_HEADING if section == "rules" else LEARNED_HEADING
    start = content.index(heading)
    nxt = content.find("\n## ", start + len(heading))
    end = len(content) if nxt == -1 else nxt
    body = content[start:end].rstrip("\n") + f"\n- {text}\n"
    write_memory_file(path, content[:start] + body + ("\n" + content[end:].lstrip("\n") if nxt != -1 else ""))


MEMORY_PROMPT = """<firm_memory>
{agent_memory}
</firm_memory>

The firm memory above is what this firm has told you about how they work, plus preferences
you have learned from them. The current execution settings in this section take precedence
for decisions the tools enforce. It lives at /memories/firms/. You keep other notes under
/memories/cases/<projectId>.md and /memories/providers/<contactId>.md (provider notes are
shared with every firm you work for). Firm memory can only change through
propose_firm_memory_update.
"""


class FirmMemoryState(MemoryState):
    # What the thread last saw of each memory file, to detect changes between model calls.
    memory_seen: NotRequired[Annotated[dict[str, str], PrivateStateAttr]]


class FreshMemoryMiddleware(MemoryMiddleware):
    """Re-read memory before every model call, not once per thread.

    Threads live for weeks, and memory can change at any time (firm staff editing it, or the
    curator applying a change earlier in the same run). When it changes, the agent also gets
    a short notice with the diff, because older turns in the thread may reflect the old version.
    """

    state_schema = FirmMemoryState

    def __init__(self, *, firm_id: str, **kwargs):
        super().__init__(**kwargs)
        self.firm_id = firm_id

    def before_agent(self, state, runtime, config):
        return None

    async def abefore_agent(self, state, runtime, config):
        return None

    def before_model(self, state, runtime):
        loaded = super().before_agent({}, runtime, {}) or {}
        contents = loaded.get("memory_contents", {})
        try:
            execution = json.dumps(policy.load_rules(self.firm_id), sort_keys=True, indent=2)
        except policy.ActionBlocked:
            execution = "Unavailable. Write tools will reject actions until the policy is corrected."
        path = firm_memory_path(self.firm_id)
        content = contents.get(path, "")
        contents[path] = f"{content.rstrip()}\n\n## Current execution settings\n{execution}\n"
        update: dict = {"memory_contents": contents, "memory_seen": contents}
        seen = state.get("memory_seen", state.get("memory_contents"))
        if seen is not None and seen != contents:
            update["messages"] = [HumanMessage(content=_change_notice(seen, contents))]
        return update

    async def abefore_model(self, state, runtime):
        return self.before_model(state, runtime)


def _change_notice(before: dict[str, str], after: dict[str, str]) -> str:
    diffs = []
    for path in sorted(set(before) | set(after)):
        old, new = before.get(path, ""), after.get(path, "")
        if old != new:
            diff = difflib.unified_diff(old.splitlines(), new.splitlines(), path, path, lineterm="", n=1)
            diffs.append("\n".join(diff))
    return ("[Notice] Firm memory has been updated since earlier in this conversation. "
            "The current version is in your system prompt.\n\n```diff\n" + "\n\n".join(diffs) + "\n```")
