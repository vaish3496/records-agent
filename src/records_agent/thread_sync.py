"""Keep the ledger's approval records in step with the task thread.

Runs before every agent run. Idempotent: every comment is interpreted once and cached in
thread_signals, so re-running never duplicates anything.

Walking the thread in order:
- A casebot comment that is an approval request (made with the request_approval tool) opens
  that request. Older casebot comments that mention "draft vN" (written before the tool
  existed, or by hand) are inferred as requests for those drafts.
- A firm user's reply is interpreted against every draft still awaiting approval: requested in
  this or an earlier request, not sent, and not superseded by a newer version for its recipient.
  - "send request #N" / "send draft #N" approves exactly that request's or draft's pending drafts,
    whichever request it was (ids are unambiguous);
  - an explicit short approval ("send", "approved", "looks good, send it") approves the latest
    request's drafts only, since it doesn't say which;
  - anything else goes to the reply classifier, which decides per pending draft by id.
- Approvals at certainty "likely" or above become approval rows bound to the request and the
  content hash of the exact draft shown. Who may approve is the firm's rule; we record the
  approver and whether they are the task's author.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Callable

from records_agent import cms, drafts
from records_agent.classifier import APPROVAL_CONFIDENCE, ReplyClassification, classify_reply
from records_agent.config import FAST_MODEL
from records_agent.db import ledger

DRAFT_MENTION = re.compile(r"\bdraft\s+v(\d+)\b", re.IGNORECASE)
NAMED_APPROVAL = re.compile(r"^\s*(?:@casebot\s+)?send\s+(request|draft)\s+#(\d+)[\s.!]*$", re.I)
APPROVAL = re.compile(
    r"^\s*(?:@\w+\s+)?(?:(?:looks good|lgtm|great|perfect)[\s,.!-]*)?"
    r"(?:(?:ok(?:ay)?|good)\s+to\s+send|send(?:\s+it)?|approved?|go ahead(?:\s+and\s+send(?:\s+it)?)?)"
    r"[\s.!]*$",
    re.IGNORECASE,
)

Classifier = Callable[[dict, list[dict], list[dict], dict, dict], ReplyClassification]


def is_approval(body: str) -> bool:
    return bool(APPROVAL.match(body))


def sync_thread_records(note_id: int, classifier: Classifier = classify_reply) -> list[str]:
    """Record approval requests and how replies answered them. Returns what was newly recorded."""
    task = cms.task(note_id)
    recorded: list[str] = []
    made: list[tuple[dict, dict]] = []  # (request, the casebot comment that made it), in thread order
    since: list[dict] = []
    for c in task["comments"]:
        if c["author"] == cms.AGENT_USERNAME:
            request = drafts.request_for_comment(c["commentId"]) or _infer_request(task, c, recorded)
            if request:
                made.append((request, c))
                since = []
            elif made:
                since.append(c)
            continue
        pending = _pending(made)
        if not pending:
            continue

        signal = _cached_signal(c["commentId"])
        if signal is None:
            signal = _interpret(c, made, pending, since, task, classifier)
            summary = ", ".join(f"{d['label']}: {d['kind']}" for d in signal["decisions"])
            recorded.append(f"reply {c['commentId']} by {c['author']}: {summary} "
                            f"({signal['source']}, confidence {signal['confidence']:.2f})")
        since.append(c)
        if signal["confidence"] >= APPROVAL_CONFIDENCE:
            requests = {r["id"]: r for r, _ in made}
            for decision in signal["decisions"]:
                request = requests.get(decision.get("request_id", signal["approval_request_id"]))
                if decision["kind"] == "approve" and request:
                    _record_approval(task, request, decision["draft_id"], c, signal, recorded)
    return recorded


# --- requests -------------------------------------------------------------------------

def _infer_request(task: dict, comment: dict, recorded: list[str]) -> dict | None:
    """A casebot comment mentioning "draft vN" that wasn't made with request_approval."""
    versions = [int(v) for v in DRAFT_MENTION.findall(comment["body"])]
    if not versions:
        return None
    found: list[dict] = []
    for version in dict.fromkeys(versions):
        candidates = ledger().query("SELECT * FROM drafts WHERE task_id = ? AND version = ?", (task["noteId"], version))
        candidates = [d for d in candidates if d["created_at"] and
                      datetime.fromisoformat(d["created_at"]) <= datetime.fromisoformat(comment["createdAt"])]
        if len(candidates) > 1:  # several recipients share this version number: use the names in the comment
            named = [d for d in candidates if d["recipient_name"] and d["recipient_name"].lower() in comment["body"].lower()]
            candidates = named if len(named) == 1 else []
        elif not candidates:
            candidates = [_placeholder_draft(task, version, comment, recorded)]
        found += candidates
    if not found:
        return None
    cur = ledger().execute(
        "INSERT OR IGNORE INTO approval_requests (task_id, comment_id, requested_from, source, created_at) "
        "VALUES (?, ?, NULL, 'inferred', ?)",
        (task["noteId"], comment["commentId"], comment["createdAt"]),
    )
    if cur.rowcount:
        for position, d in enumerate(found, start=1):
            ledger().execute(
                "INSERT INTO approval_request_drafts (request_id, draft_id, position, content_hash) VALUES (?, ?, ?, ?)",
                (cur.lastrowid, d["id"], position, d["content_hash"]),
            )
            if d["source_comment_id"] is None:
                ledger().execute("UPDATE drafts SET source_comment_id = ? WHERE id = ?", (comment["commentId"], d["id"]))
    return drafts.request_for_comment(comment["commentId"])


def _placeholder_draft(task: dict, version: int, comment: dict, recorded: list[str]) -> dict:
    """A draft mentioned in the thread before the ledger existed: no content, recipient unknown."""
    ledger().execute(
        "INSERT OR IGNORE INTO drafts (task_id, project_id, recipient_key, version, label, source, source_comment_id, created_at) "
        "VALUES (?, ?, '', ?, ?, 'backfill', ?, ?)",
        (task["noteId"], task["projectId"], version, f"Draft v{version} (recipient not recorded)",
         comment["commentId"], comment["createdAt"]),
    )
    recorded.append(f"draft v{version} (comment {comment['commentId']}, content not available)")
    return ledger().query("SELECT * FROM drafts WHERE task_id = ? AND recipient_key = '' AND version = ?",
                          (task["noteId"], version))[0]


# --- replies --------------------------------------------------------------------------

def _pending(made: list[tuple[dict, dict]]) -> list[dict]:
    """Drafts awaiting approval: requested so far, latest version per recipient, not sent.

    Each comes with the latest request that listed it (`request_id`, `requested_hash`) and
    whether that is the latest request in the thread (`in_latest`).
    """
    latest: dict[int, dict] = {}
    for request, _ in made:
        for d in request["drafts"]:
            latest[d["id"]] = {**d, "request_id": request["id"]}
    newest_version: dict[str, int] = {}
    for d in latest.values():
        newest_version[d["recipient_key"]] = max(newest_version.get(d["recipient_key"], 0), d["version"])
    # Drafts from old threads have no recipient ('') and count towards every recipient's numbering.
    newest_version[""] = max(newest_version.values(), default=0)
    sent = {r["draft_id"] for r in ledger().query(
        "SELECT draft_id FROM outbound_actions WHERE task_id = ? AND status IN ('sent', 'reserved')",
        (made[0][0]["task_id"],))} if made else set()
    last_request = made[-1][0]["id"] if made else None
    return [{**d, "in_latest": d["request_id"] == last_request} for d in latest.values()
            if d["version"] == newest_version[d["recipient_key"]] and d["id"] not in sent]


def _interpret(reply: dict, made: list[tuple[dict, dict]], pending: list[dict], since: list[dict],
               task: dict, classifier: Classifier) -> dict:
    latest, presenting = made[-1]
    # Which request each decision answers. By default the latest request that listed the draft;
    # "send request #N" answers #N itself, so the approval carries #N's route, not a later one's.
    answers = {d["id"]: d["request_id"] for d in pending}
    named = NAMED_APPROVAL.fullmatch(reply["body"])
    if named:
        target, number = named[1].lower(), int(named[2])
        if target == "request":
            in_request = {d["id"] for r, _ in made if r["id"] == number for d in r["drafts"]}
            kinds = ["approve" if d["id"] in in_request else "other" for d in pending]
            answers.update({draft_id: number for draft_id in in_request if draft_id in answers})
        else:
            kinds = ["approve" if d["id"] == number else "other" for d in pending]
        signal = {"confidence": 1.0, "evidence": reply["body"], "source": "explicit_id", "model": None}
    elif is_approval(reply["body"]):
        kinds = ["approve" if d["in_latest"] else "other" for d in pending]
        signal = {"confidence": 1.0, "evidence": reply["body"], "source": "pattern", "model": None}
    else:
        result = classifier(presenting, pending, since, reply, task)
        kinds = [result.kind_for(d["id"]) for d in pending]
        signal = {"confidence": result.confidence, "evidence": f"{result.certainty}: {result.evidence}",
                  "source": "classifier", "model": FAST_MODEL}
    signal["decisions"] = [{"draft_id": d["id"], "label": d["label"], "kind": k, "request_id": answers[d["id"]]}
                           for d, k in zip(pending, kinds)]
    signal["kind"] = kinds[0] if len(set(kinds)) == 1 else "mixed"
    signal["approval_request_id"] = latest["id"]
    ledger().execute(
        "INSERT OR IGNORE INTO thread_signals (comment_id, note_id, author, approval_request_id, kind, decisions, "
        "confidence, evidence, source, model, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (reply["commentId"], task["noteId"], reply["author"], latest["id"], signal["kind"],
         json.dumps(signal["decisions"]), signal["confidence"], signal["evidence"], signal["source"],
         signal["model"], reply["createdAt"]),
    )
    return signal


def _cached_signal(comment_id: int) -> dict | None:
    rows = ledger().query("SELECT * FROM thread_signals WHERE comment_id = ?", (comment_id,))
    if not rows:
        return None
    return {**rows[0], "decisions": json.loads(rows[0]["decisions"] or "[]")}


def _record_approval(task: dict, request: dict, draft_id: int, c: dict, signal: dict, recorded: list[str]) -> None:
    listed = next((d for d in request["drafts"] if d["id"] == draft_id), None)
    if listed is None:
        return
    is_author = int(c["author"] == task["author"])
    source = "backfill" if listed["source"] == "backfill" else signal["source"]
    cur = ledger().execute(
        "INSERT OR IGNORE INTO approvals (draft_id, approval_request_id, content_hash, approver, is_task_author, "
        "source_comment_id, at, source, confidence, evidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (draft_id, request["id"], listed["requested_hash"], c["author"], is_author, c["commentId"], c["createdAt"],
         source, signal["confidence"], signal["evidence"]),
    )
    if cur.rowcount:
        who = "the task's author" if is_author else "not the task's author"
        recorded.append(f"approval of {listed['label']} by {c['author']} ({who}), comment {c['commentId']}")
