"""Builds the deep agent for a firm."""
from __future__ import annotations

import sqlite3
from functools import cache

from deepagents import FilesystemPermission, SubAgent, create_deep_agent
from langgraph.checkpoint.sqlite import SqliteSaver

from records_agent import memory, prompts, tracing
from records_agent.config import DB_PATH, chat_model
from records_agent.context import TaskContext
from records_agent.tools import ALL_TOOLS, DRAFT_TOOLS, READ_TOOLS, place_call


@cache
def checkpointer() -> SqliteSaver:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    saver = SqliteSaver(sqlite3.connect(DB_PATH, check_same_thread=False))
    saver.setup()
    return saver


@cache
def build_agent(firm_id: str):
    memory.seed_firm_memories()
    tracing.install_world_log()
    backend = memory.agent_backend()

    def firm_memory():
        return memory.FreshMemoryMiddleware(
            firm_id=firm_id, backend=backend, sources=[memory.firm_memory_path(firm_id)],
            system_prompt=memory.MEMORY_PROMPT
        )

    subagents: list[SubAgent] = [
        {
            "name": "general-purpose",
            "description": "Researches case information without writing to the CMS or contacting providers.",
            "system_prompt": prompts.CASEBOT,
            "tools": READ_TOOLS,
            "middleware": [firm_memory(), tracing.action_log],
        },
        {
            "name": "destination_researcher",
            "description": "Works out where a request should be sent (which fax/email/phone, which "
                           "office or vendor), using contacts, notes, past outreach and phone calls. "
                           "Reports findings and confidence; never sends anything.",
            "system_prompt": prompts.DESTINATION_RESEARCHER,
            "tools": READ_TOOLS + [place_call],
            "middleware": [firm_memory(), tracing.action_log],
        },
        {
            "name": "drafter",
            "description": "Writes and saves a records request, letter of representation or other "
                           "letter for this task. Returns the saved draft id.",
            "system_prompt": prompts.DRAFTER,
            "tools": READ_TOOLS + DRAFT_TOOLS,
            "middleware": [firm_memory(), tracing.action_log],
        },
    ]

    return create_deep_agent(
        model=chat_model(callbacks=[tracing.ModelTrace()]),
        tools=ALL_TOOLS,
        system_prompt=prompts.CASEBOT,
        subagents=subagents,
        skills=["/skills/"],
        middleware=[
            firm_memory(),
            tracing.action_log,
        ],
        permissions=[
            FilesystemPermission(operations=["write"], paths=["/memories/firms/**"], mode="deny"),
            FilesystemPermission(operations=["write"], paths=["/skills/**"], mode="deny"),
        ],
        backend=backend,
        context_schema=TaskContext,
        checkpointer=checkpointer(),
        store=memory.store(),
        name=f"casebot-{firm_id}",
    )
