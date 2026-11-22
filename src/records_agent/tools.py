"""Agent tools for the local CMS, policy checks, and simulated world."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.tools import tool

from records_agent import cms, drafts, outbound, policy, world
from records_agent.context import TaskContext
from records_agent.curator import review_firm_memory_change
from records_agent.db import ledger


def _ctx(runtime: ToolRuntime) -> TaskContext:
    return runtime.context


def _json(value: Any, empty: str = "None.") -> str:
    if value in ([], {}):
        return empty
    return json.dumps(value, indent=1, default=str)


# --- CMS read -------------------------------------------------------------------------

@tool
def get_task(note_id: int) -> str:
    """Get a task with its full comment thread and completion status."""
    t = cms.task(note_id)
    return _json(t) if t else f"No task {note_id}."


@tool
def get_project(project_id: int) -> str:
    """Get a case: client, phase, incident date, team (with roles), linked contacts
    (with all phones/faxes/emails/notes), documents and case notes."""
    p = cms.project_view(project_id)
    return _json(p) if p else f"No project {project_id}."


@tool
def read_document(doc_id: str, runtime: ToolRuntime) -> str:
    """Read the text of a document on this case (e.g. a signed authorization) by its docId,
    as listed in the case's documents."""
    ctx = _ctx(runtime)
    documents = {d["docId"]: d for d in cms.project(ctx.project_id)["documents"]}
    if doc_id not in documents:
        return f"No document {doc_id} on this case."
    text = cms.document_text(ctx.project_id, doc_id)
    if text is None:
        return f"The contents of {documents[doc_id]['filename']} ({doc_id}) aren't available."
    return f"{documents[doc_id]['filename']} ({doc_id}):\n\n{text}"


@tool
def get_contact(person_id: str) -> str:
    """Get one contact (person or organization) by personId."""
    c = cms.contact(person_id)
    return _json(c) if c else f"No contact {person_id}."


@tool
def search_contacts(query: str) -> str:
    """Search all contacts (shared across cases) by any text: name, number, email, note."""
    return _json(cms.search_contacts(query), "No matches.")


@tool
def get_outreach_history(project_id: int | None = None, to: str | None = None) -> str:
    """Past outreach (calls, voicemails, faxes, emails) by anyone at the firm or by you.
    Filter by case and/or by destination number/address. With no filters, returns all."""
    return _json(cms.outreach(project_id, to), "No outreach found.")


@tool
def get_inbound_receipts(runtime: ToolRuntime) -> str:
    """Read acknowledgments and records receipts matched to the current task."""
    return _json(cms.inbound_receipts(_ctx(runtime).task_id), "No inbound receipts on this task.")


@tool
def get_current_time(runtime: ToolRuntime) -> str:
    """Current time in UTC and in the firm's time zone."""
    tz = cms.firm(_ctx(runtime).firm_id)["timezone"]
    local = world.local_now(tz)
    return f"UTC: {world.now().isoformat()}\nFirm ({tz}): {local.strftime('%A %Y-%m-%d %H:%M')}"


# --- drafts ---------------------------------------------------------------------------

@tool
def save_draft(
    recipient_contact_id: str,
    subject: str,
    body: str,
    runtime: ToolRuntime,
    attachment_doc_ids: list[str] | None = None,
) -> str:
    """Save an outgoing letter for this task and attach it to the case file. Drafts never change:
    to revise a letter, save it again (it becomes the next version for that recipient, e.g.
    "Lakeshore Orthopedics v2"). Sending tools send a saved draft by its id, exactly as saved.
    `attachment_doc_ids` are documents already on the case (e.g. a signed authorization)."""
    ctx = _ctx(runtime)
    policy.attachments(ctx, {"attachments": json.dumps(attachment_doc_ids or [])})  # unknown ids fail early
    return _json(drafts.save_draft(ctx.task_id, ctx.project_id, recipient_contact_id, subject, body,
                                   attachment_doc_ids or []))


@tool
def list_drafts(runtime: ToolRuntime) -> str:
    """All drafts for this task (including ones from before your records began), the approval
    requests you've made, and approvals recorded from the task thread: who approved which exact
    draft, in reply to which request, and whether they are the task's author."""
    ctx = _ctx(runtime)
    rows = drafts.for_task(ctx.task_id)
    for d in rows:
        d["approvals"] = drafts.approvals_for(d["id"])
        d.pop("recipient_key", None)
    requests = [
        {"approval_request_id": r["id"], "comment_id": r["comment_id"], "asked": sorted(drafts.asked(r)),
         "source": r["source"], "drafts": [{"draft_id": d["id"], "label": d["label"]} for d in r["drafts"]]}
        for r in drafts.requests_for_task(ctx.task_id)
    ]
    if not rows:
        return "No drafts yet."
    return _json({"drafts": rows, "approval_requests": requests})


@tool
def request_approval(draft_ids: list[int], approvers: list[str], message: str, runtime: ToolRuntime,
                     delivery_routes: dict[str, list[str]] | None = None) -> str:
    """Ask for approval of exact drafts. `approvers` are the usernames to ask; the firm's approval
    policy says who may approve and how many must. Supply delivery_routes keyed by draft ID as a
    string, with [channel, address] for each draft, e.g. {"12": ["fax", "312-555-0301"]}.
    The tool adds the destination, the mentions, and the explicit approval command."""
    ctx = _ctx(runtime)
    if isinstance(approvers, str):
        approvers = [approvers]
    approvers = list(dict.fromkeys(approvers))
    with ledger().transaction():
        rule = policy.approval_rule(policy.rules(ctx))
        needed = 1
        if rule:
            eligible = policy.eligible_approvers(ctx, rule)
            if not approvers or not set(approvers) <= eligible:
                raise policy.ActionBlocked("Request approval only from people who can approve this task: "
                                           f"{', '.join(sorted(eligible))}.")
            if len(approvers) < rule.count:
                raise policy.ActionBlocked(f"This firm needs {rule.count} approvers. Ask at least that many of: "
                                           f"{', '.join(sorted(eligible))}.")
            needed = rule.count
        if not delivery_routes or set(delivery_routes) != {str(draft_id) for draft_id in draft_ids}:
            raise policy.ActionBlocked("Supply a delivery route for every draft.")
        routes = {}
        for draft_id in draft_ids:
            draft = drafts.get(draft_id)
            if not draft or draft["task_id"] != ctx.task_id or draft["project_id"] != ctx.project_id or not draft["body"]:
                raise policy.ActionBlocked("Every draft must be a sendable draft on this task.")
            policy.attachments(ctx, draft)
            route = delivery_routes[str(draft_id)]
            if len(route) != 2:
                raise policy.ActionBlocked("Supply exactly [channel, address] for each draft.")
            channel, address = route
            address = policy.destination(ctx, draft["recipient_contact_id"], channel, address)
            routes[draft_id] = (channel, address, policy.approved_payload(ctx, draft, channel, address))
        return _json(drafts.create_approval_request(ctx.task_id, draft_ids, approvers, message, routes, needed))


# --- outreach -------------------------------------------------------------------------

@tool
def send_fax(draft_id: int, to_number: str, runtime: ToolRuntime) -> str:
    """Fax an exact saved draft and its attachments to a verified number. Each draft is sent at most once."""
    return _json(outbound.send(_ctx(runtime), draft_id, "fax", to_number))


@tool
def send_email(draft_id: int, to_address: str, runtime: ToolRuntime) -> str:
    """Email an exact saved draft and its attachments to a verified address. Each draft is sent at most once."""
    return _json(outbound.send(_ctx(runtime), draft_id, "email", to_address))


@tool
def place_call(to_number: str, purpose: str, leave_voicemail: bool, runtime: ToolRuntime) -> str:
    """Call a case provider during office hours. Returns the simulated outcome and any answer."""
    ctx = _ctx(runtime)
    with ledger().transaction():
        number = policy.call_target(ctx, to_number, leave_voicemail)
        result = world.place_call(number, purpose, leave_voicemail, ctx.project_id)
        answer = result.get("answer")
        summary = f'{purpose}. Vendor: {answer["name"]}, fax {answer["fax"]}' if answer else purpose
        cms.record_outreach(ctx.project_id, "call", number, result["outcome"], summary)
    return _json({"outcome": result["outcome"], "to": number, "answer": answer})


# --- CMS write ------------------------------------------------------------------------

@tool
def post_comment(note_id: int, body: str) -> str:
    """Comment on a task thread. Mention people in the body: @username or +@username."""
    return _json(cms.post_comment(note_id, body))


@tool
def post_case_note(body: str, runtime: ToolRuntime) -> str:
    """Create a new note on the case feed (not on the task). Mentions go in the body."""
    return _json(cms.post_note(_ctx(runtime).project_id, body))


@tool
def complete_task(note_id: int, runtime: ToolRuntime) -> str:
    """Mark the current task complete if the firm allows it."""
    ctx = _ctx(runtime)
    with ledger().transaction():
        settings = policy.rules(ctx)
        if note_id != ctx.task_id or not settings.get("allowCompletion", True):
            raise policy.ActionBlocked("Task completion is unavailable on this task.")
        return _json(cms.complete_task(note_id))


# --- scheduling -----------------------------------------------------------------------

@tool
def schedule_wakeup(due_at: str, reason: str, runtime: ToolRuntime) -> str:
    """Ask to be woken up on this task later (ISO 8601 time with offset, e.g.
    2026-11-23T09:30:00-08:00). You'll get a message with the reason when it's due."""
    ctx = _ctx(runtime)
    try:
        due = datetime.fromisoformat(due_at)
    except ValueError:
        return f"Could not parse {due_at!r}; use ISO 8601 with a UTC offset."
    if due.tzinfo is None:
        return "Include a UTC offset in due_at."
    with ledger().transaction():
        if due <= world.now():
            raise policy.ActionBlocked("Schedule a wake-up in the future.")
        for wakeup in ledger().query("SELECT * FROM wakeups WHERE thread_id = ? AND status = 'pending'", (ctx.thread_id,)):
            if datetime.fromisoformat(wakeup["due_at"]) == due and wakeup["reason"] == reason:
                return _json({"wakeup_id": wakeup["id"], "due_at": wakeup["due_at"]})
        cur = ledger().execute(
            "INSERT INTO wakeups (thread_id, firm_id, task_id, due_at, reason, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (ctx.thread_id, ctx.firm_id, ctx.task_id, due.isoformat(), reason, world.now().isoformat()),
        )
    return _json({"wakeup_id": cur.lastrowid, "due_at": due.isoformat()})


@tool
def list_wakeups(runtime: ToolRuntime) -> str:
    """Wake-ups you have scheduled for this task."""
    rows = ledger().query("SELECT id, due_at, reason, status FROM wakeups WHERE thread_id = ?", (_ctx(runtime).thread_id,))
    return _json(rows, "None scheduled.")


@tool
def cancel_wakeup(wakeup_id: int, runtime: ToolRuntime) -> str:
    """Cancel a scheduled wake-up."""
    ctx = _ctx(runtime)
    with ledger().transaction():
        changed = ledger().execute("UPDATE wakeups SET status = 'cancelled' WHERE id = ? AND thread_id = ? AND status = 'pending'",
                                   (wakeup_id, ctx.thread_id)).rowcount
    return "Cancelled." if changed else "No pending wake-up with that ID on this task."


# --- memory ---------------------------------------------------------------------------

@tool
def propose_firm_memory_update(change: str, evidence: str, runtime: ToolRuntime) -> str:
    """Propose adding or changing a learned preference in this firm's memory. A reviewer
    scores the proposal and applies it only if the evidence is strong. `evidence` should quote
    who said what and where (e.g. comment ids)."""
    ctx = _ctx(runtime)
    return _json(review_firm_memory_change(ctx.firm_id, ctx.project_id, ctx.task_id, change, evidence))


READ_TOOLS = [get_task, get_project, read_document, get_contact, search_contacts, get_outreach_history, get_current_time,
              get_inbound_receipts]
DRAFT_TOOLS = [save_draft, list_drafts]
OUTREACH_TOOLS = [send_fax, send_email, place_call]
CMS_WRITE_TOOLS = [request_approval, post_comment, post_case_note, complete_task]
SCHEDULING_TOOLS = [schedule_wakeup, list_wakeups, cancel_wakeup]

ALL_TOOLS = READ_TOOLS + DRAFT_TOOLS + OUTREACH_TOOLS + CMS_WRITE_TOOLS + SCHEDULING_TOOLS + [propose_firm_memory_update]
