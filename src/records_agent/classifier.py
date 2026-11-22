"""Reply classifier: what does a firm user's reply to a presented draft mean?

Only used for replies the approval pattern doesn't recognise. Precision on "approve"
matters most: a false approval is the dangerous mistake, a missed one only leaves the
audit trail incomplete (the agent still reads the thread itself).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from records_agent import tracing
from records_agent.config import FAST_MODEL, chat_model

# Pattern matches are 1.0; classifier results map certainty to a number (LLM self-reported
# floats were poorly calibrated). Approvals are recorded at "likely" or above: in the labelled
# set no non-approval was ever classified "approve" at any certainty, while requiring "certain"
# randomly dropped plain approvals like "go for it". "unsure" approvals are never recorded.
CERTAINTY_SCORE = {"certain": 1.0, "likely": 0.7, "unsure": 0.4}
APPROVAL_CONFIDENCE = CERTAINTY_SCORE["likely"]

Kind = Literal["approve", "change_request", "reject", "question", "other"]

CLASSIFIER_PROMPT = """You classify one reply in a law firm's task thread. An AI assistant (casebot) has asked for
approval to send draft letters, possibly over several approval requests in the same thread. Each draft
still awaiting approval is listed with its draft id (e.g. "draft #12") and the request it was last
asked about. Decide what the reply means for each listed draft.

- approve: the person clearly approves sending that draft exactly as it is, now. Informal wording counts
  ("yep fire it off", "go for it"). A plain approval that doesn't say which draft applies only to the
  drafts in the latest request; drafts from earlier requests are approved only if the reply clearly
  refers to them (by name, recipient, request or draft number).
- change_request: they want anything changed in that draft before it goes, even if they also say "send"
  ("send it but fix the date", "looks good, just add the CD"). A conditional approval is a change request.
- reject: don't send it, hold, wait, cancel, or not this one.
- question: they ask something and don't decide.
- other: anything else, including unclear or unrelated replies, and anything not about the drafts.

Return one decision per listed draft, identified by its draft id (the number after "draft #"). If the reply only talks about some drafts, the others get
"other". If it names a draft that isn't in the list, that doesn't approve anything in the list.

certainty: how sure you are of the decisions.
  certain - the wording leaves no real doubt. A plain, unconditional "go ahead" from the person asked is a
            certain approval, however informal.
  likely  - probably, but a careful colleague might check first.
  unsure  - ambiguous.
Be strict about what counts as approval (conditions, changes or doubt make it something else), not
about how informal it is.
evidence: the exact words that decided it."""


class ItemDecision(BaseModel):
    draft_id: int  # the draft's id as listed ("draft #12" -> 12), not its position in the list
    kind: Kind


class ReplyClassification(BaseModel):
    decisions: list[ItemDecision]
    certainty: Literal["certain", "likely", "unsure"]
    evidence: str

    @property
    def confidence(self) -> float:
        return CERTAINTY_SCORE[self.certainty]

    def kind_for(self, draft_id: int) -> Kind:
        return next((d.kind for d in self.decisions if d.draft_id == draft_id), "other")


def classify_reply(
    presenting_comment: dict,
    drafts: list[dict],
    between: list[dict],
    reply: dict,
    task: dict,
) -> ReplyClassification:
    """`drafts` are the drafts awaiting approval (each with "id", "label", and optionally "request_id"
    and "in_latest"); `presenting_comment` is the latest approval request."""
    def line(c: dict) -> str:
        return f"[{c['createdAt']}] {c['author']}: {c['body']}"

    def where(d: dict) -> str:
        if "request_id" not in d:
            return ""
        return f" (in the latest request, #{d['request_id']})" if d.get("in_latest") else f" (from earlier request #{d['request_id']})"

    numbered = "\n".join(f"- draft #{d['id']}: {d['label']}{where(d)}" for d in drafts)
    context = "\n".join([
        f"Task (created by {task['author']}): {task['body']}",
        "",
        "casebot's latest approval request:",
        line(presenting_comment),
        "",
        "Drafts awaiting approval:",
        numbered,
        "",
        "Comments since then:" if between else "No comments since then.",
        *[line(c) for c in between],
        "",
        "Reply to classify:",
        line(reply),
    ])
    llm = chat_model(FAST_MODEL, temperature=0, callbacks=[tracing.ModelTrace("reply_classifier")])
    return llm.with_structured_output(ReplyClassification, method="function_calling").invoke(
        [("system", CLASSIFIER_PROMPT), ("user", context)]
    )
