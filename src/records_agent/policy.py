"""Deterministic checks on actions that can't be undone.

Scope: anything that leaves the firm (fax, email, phone call) and completing a task. Firm
rules about those are enforced here from policies/<firm>.json, read fresh on every action.
Everything reversible (drafts, comments, case notes, who to mention, wake-ups) is left to
the agent's judgment and firm memory.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from records_agent import cms, world
from records_agent.context import TaskContext
from records_agent.db import ledger


class ActionBlocked(ValueError):
    pass


class ApprovalRule(BaseModel):
    """Who must approve a draft before it goes out."""
    model_config = ConfigDict(extra="forbid", strict=True)

    # Where approvers come from: the person who assigned the task, the case team, anyone at the
    # firm, or only the people listed in `users`.
    approvers: Literal["task_author", "case_team", "firm_staff", "named"]
    # Usernames of the people who may approve; only with approvers = "named".
    users: list[str] = Field(default_factory=list)
    # Firm staff roles allowed to approve (e.g. ["Paralegal", "Attorney"]); empty means any role.
    roles: list[str] = Field(default_factory=list)
    # How many different eligible people must each approve the exact draft and route.
    count: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def _users_only_when_named(self) -> "ApprovalRule":
        if (self.approvers == "named") != bool(self.users):
            raise ValueError('List approvers in "users" exactly when approvers is "named".')
        if len(set(self.users)) != len(self.users):
            raise ValueError("Each approver may be listed only once.")
        return self


# Shorthand kept as a plain string so existing policy files keep their approval fingerprints.
ASSIGNING_PARALEGAL = ApprovalRule(approvers="task_author", roles=["Paralegal"])


class ExecutionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    approval: Literal["assigning_paralegal", "none"] | ApprovalRule
    allowCompletion: bool
    faxOnlyContacts: list[str]
    minCallSpacingHours: int = Field(default=1, ge=0)
    minVoicemailSpacingHours: int = Field(default=0, ge=0)


def load_rules(firm_id: str) -> dict:
    try:
        settings = ExecutionPolicy.model_validate(cms.execution_policy(firm_id))
        if any(cms.contact(contact_id) is None for contact_id in settings.faxOnlyContacts):
            raise ValueError("Unknown contact in faxOnlyContacts.")
        if isinstance(settings.approval, ApprovalRule):
            staff = {s["username"] for s in cms.firm(firm_id)["staff"]}
            if any(user not in staff for user in settings.approval.users):
                raise ValueError("An approver in users is not on the firm's staff.")
        return settings.model_dump()
    except (OSError, ValueError, LookupError) as exc:
        raise ActionBlocked("Firm execution policy is missing or invalid. Ask the policy owner to review it.") from exc


def rules(ctx: TaskContext) -> dict:
    project = cms.project(ctx.project_id)
    task = cms.task(ctx.task_id)
    if (not project or project["firmId"] != ctx.firm_id or not task
            or task["projectId"] != ctx.project_id or task["assignee"] != cms.AGENT_USERNAME
            or task["isCompleted"]):
        raise ActionBlocked("The task is no longer actionable in this case.")
    if ctx.event_ids:
        pending = ledger().query(
            "SELECT id FROM events WHERE thread_id = ? AND id > ? AND type IN ('comment', 'inbound')",
            (ctx.thread_id, max(ctx.event_ids)),
        )
        if pending:
            raise ActionBlocked("A newer comment or inbound update must be processed first.")
    return load_rules(ctx.firm_id)


def normalize(channel: str, value: str) -> str:
    if channel == "email":
        return value.strip().casefold()
    number = re.sub(r"\D", "", value)
    return number[1:] if len(number) == 11 and number.startswith("1") else number


def destination(ctx: TaskContext, contact_id: str, channel: str, value: str) -> str:
    if channel not in {"fax", "email"}:
        raise ActionBlocked("A delivery route must be fax or email.")
    settings = rules(ctx)
    if not any(c["personId"] == contact_id for c in cms.project(ctx.project_id)["contacts"]):
        raise ActionBlocked("The draft recipient is not linked to this case.")
    address = normalize(channel, value)
    contact = cms.contact(contact_id)
    fax_only = settings.get("faxOnlyContacts", [])
    banned = {normalize("email", entry["address"]) for pid in fax_only
              for entry in cms.contact(pid).get("emails", [])}
    if channel == "email" and (contact_id in fax_only or address in banned):
        raise ActionBlocked("Firm policy requires fax for this recipient.")
    field, key = ("faxes", "number") if channel == "fax" else ("emails", "address")
    verified = {normalize(channel, d[key]) for d in contact.get(field, [])}
    # A named ROI vendor supplied in the structured local directory can serve this provider.
    vendor = world.roi_vendor(contact_id)
    if vendor and channel == "fax":
        number = normalize(channel, vendor["fax"])
        task = cms.task(ctx.task_id)
        staff = {member["username"] for member in cms.project(ctx.project_id)["team"]}
        supplied = [task["body"]] + [c["body"] for c in task["comments"] if c["author"] in staff]
        if (any(vendor["name"].casefold() in body.casefold() and vendor["fax"] in body for body in supplied)
                or any(o["outcome"] == "answered" and o["summary"].endswith(vendor["fax"])
                       for o in cms.outreach(ctx.project_id) if o["channel"] == "call")):
            verified.add(number)
    attempts = [o for o in cms.outreach() if o["channel"] == channel and normalize(channel, o["to"]) == address]
    if address not in verified or (attempts and attempts[-1]["outcome"] == "failed"):
        raise ActionBlocked("The destination is unverified or its last recorded attempt failed.")
    return address


def call_target(ctx: TaskContext, value: str, voicemail: bool) -> str:
    settings = rules(ctx)
    number = normalize("call", value)
    project = cms.project(ctx.project_id)
    provider = next((cms.contact(c["personId"]) for c in project["contacts"]
                     if any(normalize("call", p["number"]) == number
                            for p in cms.contact(c["personId"]).get("phones", []))), None)
    if provider is None:
        raise ActionBlocked("The phone number is not a provider number on this case.")
    hours = provider.get("officeHours", {"timezone": cms.firm(ctx.firm_id)["timezone"], "open": 9, "close": 17})
    local = world.local_now(hours["timezone"])
    if local.weekday() >= 5 or not hours["open"] <= local.hour < hours["close"]:
        raise ActionBlocked("The provider office is closed.")
    provider_numbers = {normalize("call", p["number"]) for p in provider["phones"]}
    for attempt in cms.outreach():
        if attempt["channel"] != "call" or normalize("call", attempt["to"]) not in provider_numbers:
            continue
        elapsed = world.now() - datetime.fromisoformat(attempt["at"])
        if elapsed < timedelta(hours=settings.get("minCallSpacingHours", 1)):
            raise ActionBlocked("A call to this provider is still in its cooldown period.")
        if (voicemail and attempt["outcome"] == "voicemail"
                and elapsed < timedelta(hours=settings.get("minVoicemailSpacingHours", 0))):
            raise ActionBlocked("A recent voicemail is already on record.")
    return number


def approval_rule(settings: dict) -> ApprovalRule | None:
    """The firm's approval requirement, or None when drafts may go out without approval."""
    approval = settings.get("approval")
    if approval == "none":
        return None
    if approval == "assigning_paralegal":
        return ASSIGNING_PARALEGAL
    return ApprovalRule.model_validate(approval)


def eligible_approvers(ctx: TaskContext, rule: ApprovalRule) -> set[str]:
    """Current firm staff who may approve on this task. Roles come from the firm's staff list,
    so someone who left the firm or changed role stops counting immediately."""
    roles = {s["username"]: s["role"] for s in cms.firm(ctx.firm_id)["staff"]}
    if rule.approvers == "task_author":
        pool = {cms.task(ctx.task_id)["author"]}
    elif rule.approvers == "case_team":
        pool = {member["username"] for member in cms.project(ctx.project_id)["team"]}
    elif rule.approvers == "named":
        pool = set(rule.users)
    else:
        pool = set(roles)
    eligible = {u for u in pool if u in roles and (not rule.roles or roles[u] in rule.roles)}
    if len(eligible) < rule.count:
        raise ActionBlocked(f"Under this firm's approval policy, fewer than {rule.count} people can approve "
                            "this task. Ask the policy owner to review it.")
    return eligible


def _attachments(ctx: TaskContext, draft: dict) -> list[dict]:
    docs = {entry["docId"]: entry for entry in cms.project(ctx.project_id)["documents"]}
    ids = json.loads(draft["attachments"] or "[]")
    if len(set(ids)) != len(ids) or any(doc_id not in docs for doc_id in ids):
        raise ActionBlocked("Every attachment must be a distinct document on this case.")
    return [docs[doc_id] for doc_id in ids]


def attachments(ctx: TaskContext, draft: dict) -> list[str]:
    return [doc["filename"] for doc in _attachments(ctx, draft)]


def approved_payload(ctx: TaskContext, draft: dict, channel: str, address: str) -> str:
    documents = _attachments(ctx, draft)
    stored = {d["doc_id"]: d["content"] for d in ledger().query(
        "SELECT doc_id, content FROM cms_documents WHERE project_id = ?", (ctx.project_id,))}
    payload = {
        # Only settings that change whether or where this letter may go; tuning call spacing
        # shouldn't invalidate approvals.
        "policy": {k: v for k, v in load_rules(ctx.firm_id).items() if k in ("approval", "faxOnlyContacts")},
        "contact": draft["recipient_contact_id"],
        "channel": channel,
        "address": address,
        "subject": draft["subject"],
        "body": draft["body"],
        "attachments": [(doc["docId"], doc["filename"], stored.get(doc["docId"])) for doc in documents],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def authorize_draft(ctx: TaskContext, draft: dict, channel: str, address: str) -> dict | None:
    from records_agent import drafts

    rule = approval_rule(rules(ctx))
    if rule is None:
        return None
    eligible = eligible_approvers(ctx, rule)
    digest = drafts.content_hash(draft["subject"], draft["body"], json.loads(draft["attachments"] or "[]"))
    versions = [d["version"] for d in drafts.for_task(ctx.task_id) if d["recipient_key"] == draft["recipient_key"]]
    if draft["version"] != max(versions):
        raise ActionBlocked("A newer draft exists for this recipient.")

    requests = drafts.requests_for_task(ctx.task_id)
    matching = [(r, d) for r in requests for d in r["drafts"] if d["id"] == draft["id"]]
    if not matching:
        raise ActionBlocked("An eligible approver has not approved this draft.")
    # A draft can be presented more than once, e.g. by fax and then by email. Only a request that
    # presented exactly this route and payload, to enough eligible approvers, can authorize this send.
    payload = approved_payload(ctx, draft, channel, address)
    same_route = [(r, d) for r, d in matching
                  if d["requested_hash"] == digest and d["requested_channel"] == channel
                  and d["requested_destination"] == address and d["requested_payload_hash"] == payload]
    if not same_route:
        raise ActionBlocked("Request approval for this exact draft and delivery route.")
    same_route = [(r, d) for r, d in same_route if len(drafts.asked(r) & eligible) >= rule.count]
    if not same_route:
        raise ActionBlocked("Too few of the people asked can still approve this task. Request approval again "
                            f"from: {', '.join(sorted(eligible))}.")

    task = cms.task(ctx.task_id)
    staff = {s["username"] for s in cms.firm(ctx.firm_id)["staff"]}
    comments = {c["commentId"]: i for i, c in enumerate(task["comments"])}
    if any(comments.get(r["comment_id"]) is None for r, _ in same_route):
        raise ActionBlocked("The approval request is no longer on the task thread.")
    # Unreviewed replies count from the draft's latest presentation, on any route. Holds count
    # from the request whose approval is used (below): re-presenting a held draft must not
    # revive an approval given before the hold.
    request_position = max(comments.get(r["comment_id"], -1) for r, _ in matching)
    holds: list[int] = []
    first_position = min(comments[r["comment_id"]] for r, _ in matching if r["comment_id"] in comments)
    after = task["comments"][first_position + 1:]
    signals = {r["comment_id"]: r for r in ledger().query(
        "SELECT * FROM thread_signals WHERE note_id = ?", (ctx.task_id,))}
    for comment in after:
        if comment["author"] not in staff:
            continue
        signal = signals.get(comment["commentId"])
        if signal is None:
            if comments[comment["commentId"]] > request_position:
                raise ActionBlocked("A newer staff reply must be reviewed before sending.")
            continue
        for decision in json.loads(signal["decisions"]):
            if decision["draft_id"] != draft["id"]:
                continue
            if decision["kind"] == "change_request":
                raise ActionBlocked("Staff asked to hold or revise this draft. This draft can't be sent: save a revised "
                                    "draft (or the same text again if staff withdrew the change) and request approval "
                                    "for it.")
            if decision["kind"] == "reject":
                holds.append(comments[comment["commentId"]])

    recorded = drafts.approvals_for(draft["id"])
    held = False
    received = 0
    for request, _ in reversed(same_route):
        presented_at = comments[request["comment_id"]]
        if any(position > presented_at for position in holds):
            held = True  # staff held this draft after this request; its approval no longer counts
            continue
        is_later_request = any(r["id"] < request["id"] for r in requests)
        counted = drafts.asked(request) & eligible
        approvals = [a for a in recorded
                     if a["approval_request_id"] == request["id"] and a["approver"] in counted
                     and a["content_hash"] == digest and a["confidence"] == 1.0
                     and comments.get(a["source_comment_id"], -1) > presented_at
                     and (not is_later_request or a["source"] == "explicit_id")]
        approvers = sorted({a["approver"] for a in approvals})
        if len(approvers) >= rule.count:
            return {**approvals[-1], "approvers": approvers}
        received = max(received, len(approvers))
    if held:
        raise ActionBlocked("Staff asked to hold or revise this draft. Approvals given before the hold no longer "
                            "count. Once the hold is lifted, present the draft again with request_approval and wait "
                            "for an explicit approval of that new request.")
    raise ActionBlocked(f"Still waiting for approval of this exact request ({received} of {rule.count} "
                        "required approvers so far).")
