"""Memory curator: decides whether a proposed change to a firm's memory is justified.

A separate LLM call with its own prompt and no tools, so the agent can't skip or
argue with it. Every proposal and decision is logged to memory_changes.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from records_agent import cms, memory, tracing, world
from records_agent.config import CURATOR_THRESHOLD, FAST_MODEL, chat_model
from records_agent.db import ledger

CURATOR_PROMPT = """You are the keeper of a law firm's memory file for an AI records assistant.
The file holds the firm's own rules (written by humans) and preferences the assistant has
learned. Changing it affects every future case at the firm, so you are skeptical: a
change needs a very strong reason.

Score the proposal from 1 to 5:
5 - explicit, general instruction from firm staff with authority over the process, clearly meant for the future
4 - explicit instruction from firm staff, likely general, or the same preference shown repeatedly
3 - clear preference from firm staff that will plausibly recur at this firm
2 - plausible but inferred by the assistant, ambiguous, or specific to one case or one task
1 - speculation, a one-off, or it contradicts the firm rules

Decide:
- apply: score is 3 or more and it belongs in firm-wide memory
- redirect_to_case_memory: true and useful, but only about this one case
- reject: otherwise. Always reject anything that contradicts or weakens the "Firm rules" section or
  the enforced execution settings (those are maintained by people in configuration, and a learned
  preference can't change them).

If applying, write `final_text` as one concise bullet (without the leading "- ") that will be
added under "Learned preferences", including who it came from and when."""


class CuratorVerdict(BaseModel):
    score: int = Field(ge=1, le=5)
    decision: Literal["apply", "redirect_to_case_memory", "reject"]
    rationale: str
    final_text: str = Field(default="", description="Bullet text to store, if applying or redirecting.")


def review_firm_memory_change(firm_id: str, project_id: int, task_id: int, change: str, evidence: str) -> dict:
    path = memory.firm_memory_path(firm_id)
    current = memory.read_memory_file(path) or memory.initial_firm_memory(firm_id)
    staff = cms.firm(firm_id)["staff"]
    enforced = cms.execution_policy(firm_id)
    llm = chat_model(FAST_MODEL, temperature=0, callbacks=[tracing.ModelTrace("memory_curator")]).with_structured_output(CuratorVerdict, method="function_calling")
    verdict: CuratorVerdict = llm.invoke([
        ("system", CURATOR_PROMPT),
        ("user", f"Current firm memory:\n{current}\n\nEnforced execution settings: {enforced}\n\nFirm staff: {staff}\n\n"
                 f"Proposed change:\n{change}\n\nEvidence offered by the assistant:\n{evidence}"),
    ])

    decision = verdict.decision
    if decision == "apply" and verdict.score < CURATOR_THRESHOLD:
        decision = "reject"

    applied = ""
    if decision == "apply":
        applied = verdict.final_text.strip()
        memory.write_memory_file(path, current.rstrip("\n") + f"\n- {applied}\n")
    elif decision == "redirect_to_case_memory" and verdict.final_text:
        case_path = f"/memories/cases/{project_id}.md"
        existing = memory.read_memory_file(case_path) or f"# Case {project_id}\n"
        applied = verdict.final_text.strip()
        memory.write_memory_file(case_path, existing.rstrip("\n") + f"\n- {applied}\n")

    ledger().execute(
        "INSERT INTO memory_changes (firm_id, task_id, proposed_change, evidence, score, decision, rationale, applied_text, at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (firm_id, task_id, change, evidence, verdict.score, decision, verdict.rationale, applied, world.now().isoformat()),
    )
    return {"score": verdict.score, "decision": decision, "rationale": verdict.rationale, "stored_text": applied}
