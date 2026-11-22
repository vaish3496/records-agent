"""Send a draft at most once: reserve, check, dispatch, record.

Whether a different letter to the same recipient is a duplicate (e.g. another task already
asked for the same records) is the agent's judgment; it sees the outreach history.
"""
from __future__ import annotations

import json

from records_agent import cms, drafts, policy, world
from records_agent.context import TaskContext
from records_agent.db import ledger


def send(ctx: TaskContext, draft_id: int, channel: str, value: str) -> dict:
    draft = drafts.get(draft_id)
    if not draft or draft["task_id"] != ctx.task_id or draft["project_id"] != ctx.project_id or not draft["body"]:
        raise policy.ActionBlocked("No sendable draft on this task with that ID.")
    contact_id = draft["recipient_contact_id"]

    def preflight():
        address = policy.destination(ctx, contact_id, channel, value)
        approval = policy.authorize_draft(ctx, draft, channel, address)
        return address, policy.attachments(ctx, draft), approval, policy.approved_payload(ctx, draft, channel, address)

    db = ledger()
    with db.transaction():
        address, _, _, _ = preflight()
        actions = db.query("SELECT * FROM outbound_actions WHERE project_id = ? AND contact_id = ?",
                           (ctx.project_id, contact_id))
        for action in actions:
            if action["status"] == "reserved":
                raise policy.ActionBlocked("An earlier send may have gone out. Check its outcome before retrying.")
            if action["draft_id"] == draft_id:
                return {**json.loads(action["result"]), "status": "already_sent"}
        legacy = db.query(
            "SELECT result FROM action_log WHERE task_id = ? AND tool IN ('send_email', 'send_fax') "
            "AND CASE WHEN json_valid(args) THEN json_extract(args, '$.draft_id') END = ? "
            "AND CASE WHEN json_valid(result) THEN json_extract(result, '$.status') END = 'sent'",
            (ctx.task_id, draft_id),
        )
        if legacy:
            return {**json.loads(legacy[-1]["result"]), "status": "already_sent"}
        reservation = db.execute(
            "INSERT INTO outbound_actions (project_id, task_id, contact_id, draft_id, purpose, channel, destination, status) "
            "VALUES (?, ?, ?, ?, 'send', ?, ?, 'reserved')",
            (ctx.project_id, ctx.task_id, contact_id, draft_id, channel, address),
        ).lastrowid

    with db.transaction():
        try:
            address, names, approval, payload_hash = preflight()
        except policy.ActionBlocked:
            # No world action has started. The reservation is safe to release.
            db.execute("DELETE FROM outbound_actions WHERE id = ?", (reservation,))
            approval_error = True
        else:
            approval_error = False
            if channel == "fax":
                document = f"Subject: {draft['subject']}\n\n{draft['body']}\n\nAttachments: {', '.join(names) or 'none'}"
                response = world.stub.send_fax(address, document, project_id=ctx.project_id)
            else:
                response = world.stub.send_email(address, draft["subject"], draft["body"], names, project_id=ctx.project_id)
            result = {"status": "sent", f"{channel}_id": response["id"], "to": address,
                      "draft": draft["label"], "attachments": names, "approval_at_send": approval,
                      "payload_hash": payload_hash}
            cms.record_outreach(ctx.project_id, channel, address, "sent", f"Sent {draft['label']}: {draft['subject']}")
            db.execute("UPDATE outbound_actions SET status = 'sent', result = ? WHERE id = ?",
                       (json.dumps(result), reservation))
    if approval_error:
        raise policy.ActionBlocked("The send became unauthorized before dispatch. Recheck the task.")
    return result
