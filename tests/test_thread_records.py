"""Offline tests for drafts, approval requests and thread syncing (fake classifier, no API calls)."""
import pytest

from records_agent import cms, drafts, thread_sync
from records_agent.classifier import ItemDecision, ReplyClassification

LEGACY_TASK = 900101  # Harlow: old casebot comment "draft v1", jreyes "send", dpike asks for a change
TASK = 900102         # Harlow, by jreyes, empty thread
PROJECT = 5001
LAKESHORE, MIDTOWN = "p-200", "p-201"


def fake_classifier(*kinds, certainty="certain"):
    """Returns the given kind per listed draft (one kind = same for all)."""
    calls = []

    def classify(presenting, listed, between, reply, task):
        calls.append(reply["body"])
        per = kinds if len(kinds) == len(listed) else kinds[:1] * len(listed)
        return ReplyClassification(
            decisions=[ItemDecision(draft_id=d["id"], kind=k) for d, k in zip(listed, per)],
            certainty=certainty, evidence=reply["body"])

    classify.calls = calls
    return classify


def save(recipient, task_id=TASK, body="Please send records."):
    return drafts.save_draft(task_id, PROJECT, recipient, "Records request", body, ["d-1"])


def approved(task_id=TASK):
    from records_agent.db import ledger
    return ledger().query(
        "SELECT d.label, a.approver, a.is_task_author, a.approval_request_id AS request, a.source "
        "FROM approvals a JOIN drafts d ON d.id = a.draft_id WHERE d.task_id = ? ORDER BY a.source_comment_id, d.id",
        (task_id,))


# --- patterns ---------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    "send", "Send.", "send it", "approved", "ok to send", "LGTM, send", "@casebot send",
    "Looks good, send it.", "Go ahead and send it.",
])
def test_pattern_accepts_explicit_approvals(body):
    assert thread_sync.is_approval(body)


@pytest.mark.parametrize("body", [
    "send the draft to lakeshore tomorrow", "hold on, change the date range", "don't send",
    "send me a copy", "send it but fix the date", "who did you send it to?", "send the Midtown one",
])
def test_pattern_rejects_everything_else(body):
    assert not thread_sync.is_approval(body)


# --- drafts -----------------------------------------------------------------------------

def test_versions_count_per_recipient(fresh_ledger):
    assert [save(LAKESHORE)["label"], save(MIDTOWN)["label"], save(LAKESHORE)["label"]] == [
        "Lakeshore Orthopedics v1", "Midtown Imaging Center v1", "Lakeshore Orthopedics v2"]


def test_drafts_from_old_threads_count_towards_every_recipient(fresh_ledger):
    thread_sync.sync_thread_records(LEGACY_TASK, fake_classifier("change_request"))  # creates placeholder v1
    assert save(LAKESHORE, task_id=LEGACY_TASK)["label"] == "Lakeshore Orthopedics v2"


def test_request_rejects_drafts_without_content_or_from_other_tasks(fresh_ledger):
    thread_sync.sync_thread_records(LEGACY_TASK, fake_classifier("change_request"))
    placeholder = drafts.for_task(LEGACY_TASK)[0]
    with pytest.raises(ValueError, match="no stored content"):
        drafts.create_approval_request(LEGACY_TASK, [placeholder["id"]], ["jreyes"], "Please approve.")
    with pytest.raises(ValueError, match="not a draft on this task"):
        drafts.create_approval_request(TASK, [placeholder["id"]], ["jreyes"], "Please approve.")


def test_request_comment_lists_exact_drafts(fresh_ledger):
    a, b = save(LAKESHORE), save(MIDTOWN)
    req = drafts.create_approval_request(TASK, [a["draft_id"], b["draft_id"]], ["jreyes"], "@jreyes Both letters are ready.")
    body = cms.task(TASK)["comments"][-1]["body"]
    assert body.startswith("@jreyes Both letters are ready.")
    assert f"① Lakeshore Orthopedics v1 (draft #{a['draft_id']})" in body
    assert f"② Midtown Imaging Center v1 (draft #{b['draft_id']})" in body
    assert [d["id"] for d in drafts.request_for_comment(req["comment_id"])["drafts"]] == [a["draft_id"], b["draft_id"]]


# --- approvals against requests ---------------------------------------------------------

def test_send_approves_every_draft_in_the_request(fresh_ledger):
    a, b = save(LAKESHORE), save(MIDTOWN)
    req = drafts.create_approval_request(TASK, [a["draft_id"], b["draft_id"]], ["jreyes"], "Both ready.")
    cms.post_comment(TASK, "send", author="jreyes")
    thread_sync.sync_thread_records(TASK, fake_classifier("other"))
    assert approved() == [
        {"label": "Lakeshore Orthopedics v1", "approver": "jreyes", "is_task_author": 1, "request": req["approval_request_id"], "source": "pattern"},
        {"label": "Midtown Imaging Center v1", "approver": "jreyes", "is_task_author": 1, "request": req["approval_request_id"], "source": "pattern"},
    ]


def test_partial_approval_only_approves_named_draft(fresh_ledger):
    a, b = save(LAKESHORE), save(MIDTOWN)
    drafts.create_approval_request(TASK, [a["draft_id"], b["draft_id"]], ["jreyes"], "Both ready.")
    cms.post_comment(TASK, "send the Midtown one, hold Lakeshore", author="jreyes")
    classify = fake_classifier("reject", "approve")
    thread_sync.sync_thread_records(TASK, classify)
    assert [r["label"] for r in approved()] == ["Midtown Imaging Center v1"]
    assert classify.calls == ["send the Midtown one, hold Lakeshore"]


def test_revision_after_request_is_not_covered_by_its_approval(fresh_ledger):
    a = save(LAKESHORE)
    drafts.create_approval_request(TASK, [a["draft_id"]], ["jreyes"], "Ready.")
    revised = save(LAKESHORE, body="Please send records from 8/1.")
    cms.post_comment(TASK, "send", author="jreyes")
    thread_sync.sync_thread_records(TASK, fake_classifier("other"))
    assert [r["label"] for r in approved()] == ["Lakeshore Orthopedics v1"]
    assert drafts.approvals_for(revised["draft_id"]) == []


def test_reply_applies_to_latest_request_only(fresh_ledger):
    a = save(LAKESHORE)
    drafts.create_approval_request(TASK, [a["draft_id"]], ["jreyes"], "Ready.")
    b = save(LAKESHORE, body="v2 text")
    drafts.create_approval_request(TASK, [b["draft_id"]], ["jreyes"], "Revised.")
    cms.post_comment(TASK, "send", author="jreyes")
    thread_sync.sync_thread_records(TASK, fake_classifier("other"))
    assert [r["label"] for r in approved()] == ["Lakeshore Orthopedics v2"]


def test_approval_by_someone_else_is_marked_not_task_author(fresh_ledger):
    a = save(LAKESHORE)
    drafts.create_approval_request(TASK, [a["draft_id"]], ["jreyes"], "Ready.")
    cms.post_comment(TASK, "Looks good, send it.", author="dpike")
    thread_sync.sync_thread_records(TASK, fake_classifier("other"))
    assert approved()[0]["approver"] == "dpike" and approved()[0]["is_task_author"] == 0


def test_unsure_classifier_approval_is_not_recorded(fresh_ledger):
    a = save(LAKESHORE)
    drafts.create_approval_request(TASK, [a["draft_id"]], ["jreyes"], "Ready.")
    cms.post_comment(TASK, "sure I guess", author="jreyes")
    thread_sync.sync_thread_records(TASK, fake_classifier("approve", certainty="unsure"))
    assert approved() == []


def test_sync_is_idempotent_and_classifies_each_reply_once(fresh_ledger):
    a = save(LAKESHORE)
    drafts.create_approval_request(TASK, [a["draft_id"]], ["jreyes"], "Ready.")
    cms.post_comment(TASK, "yep fire it off", author="jreyes")
    classify = fake_classifier("approve")
    thread_sync.sync_thread_records(TASK, classify)
    assert thread_sync.sync_thread_records(TASK, classify) == []
    assert len(classify.calls) == 1 and len(approved()) == 1


def test_replies_before_any_request_are_ignored(fresh_ledger):
    cms.post_comment(TASK, "send", author="jreyes")
    classify = fake_classifier("approve")
    assert thread_sync.sync_thread_records(TASK, classify) == []
    assert classify.calls == []


# --- history from before the tool existed -----------------------------------------------

def test_legacy_thread_infers_request_and_classifies_change(fresh_ledger):
    classify = fake_classifier("change_request")
    thread_sync.sync_thread_records(LEGACY_TASK, classify)
    assert approved(LEGACY_TASK) == [{"label": "Draft v1 (recipient not recorded)", "approver": "jreyes",
                                      "is_task_author": 1, "request": 1, "source": "backfill"}]
    assert classify.calls == ["@casebot hold on, change the date range to start 8/1/2026, client saw them once before the accident."]


def test_inferred_mention_is_resolved_by_recipient_name_when_versions_clash(fresh_ledger):
    save(LAKESHORE), save(MIDTOWN)
    cms.post_comment(TASK, "@jreyes Draft v1 to Midtown Imaging Center is ready, reply send.")
    cms.post_comment(TASK, "send", author="jreyes")
    thread_sync.sync_thread_records(TASK, fake_classifier("other"))
    assert [r["label"] for r in approved()] == ["Midtown Imaging Center v1"]


def test_ambiguous_inferred_mention_records_nothing(fresh_ledger):
    save(LAKESHORE), save(MIDTOWN)
    cms.post_comment(TASK, "@jreyes Draft v1 is ready, reply send.")
    cms.post_comment(TASK, "send", author="jreyes")
    thread_sync.sync_thread_records(TASK, fake_classifier("other"))
    assert approved() == []


# --- several approval requests in one thread --------------------------------------------

def two_requests():
    """Lakeshore requested, a new ask and unrelated chatter arrive, then Midtown requested."""
    lake = save(LAKESHORE)
    first = drafts.create_approval_request(TASK, [lake["draft_id"]], ["jreyes"], "Lakeshore ready.")
    cms.post_comment(TASK, "@casebot also get the CD from Midtown while you're at it", author="jreyes")
    cms.post_comment(TASK, "Client called, she moved to Evanston.", author="tmoss")
    mid = save(MIDTOWN)
    second = drafts.create_approval_request(TASK, [mid["draft_id"]], ["jreyes"], "Midtown ready.")
    return lake, mid, first["approval_request_id"], second["approval_request_id"]


def test_explicit_approval_of_an_older_request_after_a_newer_one(fresh_ledger):
    lake, mid, first, second = two_requests()
    cms.post_comment(TASK, f"send request #{first}", author="jreyes")
    thread_sync.sync_thread_records(TASK, fake_classifier("other"))
    assert approved() == [{"label": "Lakeshore Orthopedics v1", "approver": "jreyes", "is_task_author": 1,
                           "request": first, "source": "explicit_id"}]


def test_explicit_approval_of_an_older_draft_by_id(fresh_ledger):
    lake, mid, first, second = two_requests()
    cms.post_comment(TASK, f"send draft #{lake['draft_id']}", author="jreyes")
    thread_sync.sync_thread_records(TASK, fake_classifier("other"))
    assert [(r["label"], r["request"]) for r in approved()] == [("Lakeshore Orthopedics v1", first)]


def test_bare_send_after_two_requests_approves_only_the_latest(fresh_ledger):
    lake, mid, first, second = two_requests()
    cms.post_comment(TASK, "send", author="jreyes")
    thread_sync.sync_thread_records(TASK, fake_classifier("other"))
    assert [(r["label"], r["request"]) for r in approved()] == [("Midtown Imaging Center v1", second)]


def test_classifier_sees_pending_drafts_from_earlier_requests(fresh_ledger):
    lake, mid, first, second = two_requests()
    seen = []

    def classify(presenting, listed, between, reply, task):
        seen.append([(d["id"], d["request_id"], d["in_latest"]) for d in listed])
        names_lakeshore = "Lakeshore" in reply["body"]
        kinds = {lake["draft_id"]: "approve" if names_lakeshore else "other", mid["draft_id"]: "other"}
        return ReplyClassification(decisions=[ItemDecision(draft_id=d["id"], kind=kinds[d["id"]]) for d in listed],
                                   certainty="certain", evidence=reply["body"])

    cms.post_comment(TASK, "the Lakeshore one is fine", author="jreyes")
    thread_sync.sync_thread_records(TASK, classify)
    # chatter before the second request was read against Lakeshore only; the reply sees both
    assert seen[-1] == [(lake["draft_id"], first, False), (mid["draft_id"], second, True)]
    assert [(r["label"], r["request"]) for r in approved()] == [("Lakeshore Orthopedics v1", first)]


def test_sent_and_superseded_drafts_are_not_pending(fresh_ledger):
    from records_agent.db import ledger
    lake, mid, first, second = two_requests()
    ledger().execute("INSERT INTO outbound_actions (project_id, task_id, contact_id, draft_id, purpose, channel, "
                     "destination, status) VALUES (5001, ?, ?, ?, 'send', 'fax', '3125550301', 'sent')",
                     (TASK, LAKESHORE, lake["draft_id"]))
    revised = save(MIDTOWN, body="Revised Midtown letter.")
    third = drafts.create_approval_request(TASK, [revised["draft_id"]], ["jreyes"], "Revised Midtown.")
    seen = []

    def classify(presenting, listed, between, reply, task):
        seen.append([d["label"] for d in listed])
        return ReplyClassification(decisions=[], certainty="certain", evidence=reply["body"])

    cms.post_comment(TASK, "will look tomorrow", author="jreyes")
    thread_sync.sync_thread_records(TASK, classify)
    assert seen[-1] == ["Midtown Imaging Center v2"]
