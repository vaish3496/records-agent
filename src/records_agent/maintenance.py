"""Housekeeping for the local simulation."""
from __future__ import annotations

from records_agent import cms
from records_agent.db import ledger
from records_agent.router import thread_id_for


def reset_task(task_id: int) -> dict[str, int]:
    """Forget everything about one task: its agent thread, logs, drafts, and what it wrote to the CMS.

    Firm memory and case/provider memory are kept (they're shared across tasks).
    """
    task = cms.task(task_id)
    firm_id = cms.project(task["projectId"])["firmId"]
    tid = thread_id_for(firm_id, task_id)
    run_ids = [r["id"] for r in ledger().query("SELECT id FROM runs WHERE thread_id = ?", (tid,))]
    draft_ids = [r["id"] for r in ledger().query("SELECT id FROM drafts WHERE task_id = ?", (task_id,))]
    request_ids = [r["id"] for r in ledger().query("SELECT id FROM approval_requests WHERE task_id = ?", (task_id,))]

    def delete(sql: str, params: tuple) -> int:
        return ledger().execute(sql, params).rowcount

    # Outreach logged before rows were tagged with their thread: match it to this thread's sends.
    untagged_outreach = 0
    for w in ledger().query(
        "SELECT json_extract(request, '$.to') AS dest, json_extract(request, '$.project_id') AS project "
        "FROM world_log WHERE thread_id = ? AND action IN ('send_fax', 'send_email', 'place_call')", (tid,)
    ):
        untagged_outreach += delete(
            "DELETE FROM outreach WHERE thread_id IS NULL AND source = 'agent' AND project_id = ? AND \"to\" = ?",
            (w["project"], w["dest"]),
        )

    counts = {
        "checkpoints": delete("DELETE FROM checkpoints WHERE thread_id = ?", (tid,)),
        "checkpoint_writes": delete("DELETE FROM writes WHERE thread_id = ?", (tid,)),
        "runs": delete("DELETE FROM runs WHERE thread_id = ?", (tid,)),
        "model_calls": delete("DELETE FROM model_calls WHERE thread_id = ?", (tid,)),
        "tool_calls": delete("DELETE FROM action_log WHERE thread_id = ?", (tid,)),
        "world_calls": delete("DELETE FROM world_log WHERE thread_id = ?", (tid,)),
        "outbound_actions": delete("DELETE FROM outbound_actions WHERE task_id = ?", (task_id,)),
        "inbound_receipts": delete("DELETE FROM inbound_receipts WHERE task_id = ?", (task_id,)),
        "events": delete("DELETE FROM events WHERE thread_id = ?", (tid,)),
        "wakeups": delete("DELETE FROM wakeups WHERE thread_id = ?", (tid,)),
        "approvals": sum(delete("DELETE FROM approvals WHERE draft_id = ?", (d,)) for d in draft_ids),
        "approval_request_drafts": sum(delete("DELETE FROM approval_request_drafts WHERE request_id = ?", (r,))
                                       for r in request_ids),
        "approval_requests": delete("DELETE FROM approval_requests WHERE task_id = ?", (task_id,)),
        "drafts": delete("DELETE FROM drafts WHERE task_id = ?", (task_id,)),
        "thread_signals": delete("DELETE FROM thread_signals WHERE note_id = ?", (task_id,)),
        "comments": delete("DELETE FROM cms_comments WHERE note_id = ?", (task_id,)),
        "completions": delete("DELETE FROM cms_task_completions WHERE note_id = ?", (task_id,)),
        "case_notes": delete("DELETE FROM cms_notes WHERE thread_id = ?", (tid,)),
        "documents": delete("DELETE FROM cms_documents WHERE thread_id = ? OR filename LIKE ?",
                            (tid, f"draft_{task_id}_%")),
        "outreach": delete("DELETE FROM outreach WHERE thread_id = ?", (tid,)) + untagged_outreach,
        "memory_changes": delete("DELETE FROM memory_changes WHERE task_id = ?", (task_id,)),
    }
    for run_id in run_ids:  # rows logged before thread_id was known
        counts["model_calls"] += delete("DELETE FROM model_calls WHERE run_id = ?", (run_id,))
        counts["world_calls"] += delete("DELETE FROM world_log WHERE run_id = ?", (run_id,))
    return {k: v for k, v in counts.items() if v}
