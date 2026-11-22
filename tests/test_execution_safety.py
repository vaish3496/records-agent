"""Offline regressions for write policy and the local event lifecycle."""
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace

import pytest

from records_agent import cms, drafts, policy, router, thread_sync, tools, world
from records_agent.classifier import ItemDecision, ReplyClassification
from records_agent.context import TaskContext
from records_agent.db import Ledger


@pytest.fixture(autouse=True)
def isolate_world():
    before = world.now()
    log = list(world.WORLD.log)
    yield
    world.set_now(before)
    world.WORLD.log[:] = log


def runtime(task_id, event_ids=()):
    project_id = cms.task(task_id)["projectId"]
    firm = cms.project(project_id)["firmId"]
    return SimpleNamespace(context=TaskContext(firm, project_id, task_id, f"{firm}:{task_id}", event_ids))


def letter(rt, contact, body="Please send records.", attachments=()):
    return json.loads(tools.save_draft.func(contact, "Records request", body, rt, list(attachments)))["draft_id"]


def present(rt, draft, channel="fax", address="312-555-0301", approvers=("jreyes",)):
    return json.loads(tools.request_approval.func(
        [draft], list(approvers), "Please review.", rt, {str(draft): [channel, address]},
    ))["approval_request_id"]


def decision(kind):
    def classify(*args):
        return ReplyClassification(
            decisions=[ItemDecision(draft_id=d["id"], kind=kind) for d in args[1]],
            certainty="certain", evidence=args[3]["body"],
        )
    return classify


def reply(rt, text, author="jreyes", classifier=None):
    cms.post_comment(rt.context.task_id, text, author=author)
    thread_sync.sync_thread_records(rt.context.task_id, classifier or no_model)


def no_model(*args):
    pytest.fail("Unexpected model classification in offline test")


def sends():
    return [entry for entry in world.WORLD.log if entry["action"] in {"send_fax", "send_email"}]


def test_harlow_legacy_hold_and_revision(fresh_ledger):
    rt = runtime(900101)
    thread_sync.sync_thread_records(900101, decision("change_request"))
    legacy = drafts.for_task(900101)[0]["id"]
    with pytest.raises(policy.ActionBlocked, match="No sendable draft"):
        tools.send_fax.func(legacy, "312-555-0301", rt)
    revision = letter(rt, "p-200", "Please send records starting August 1.", ["d-1"])
    request = present(rt, revision)
    thread_sync.sync_thread_records(900101, no_model)
    reply(rt, "send")  # could have been written for the old notification
    with pytest.raises(policy.ActionBlocked, match="Still waiting"):
        tools.send_fax.func(revision, "312-555-0301", rt)
    reply(rt, f"send request #{request}")
    assert json.loads(tools.send_fax.func(revision, "+1 (312) 555-0301", rt))["status"] == "sent"
    assert sends()[-1]["to"] == "3125550301"


def test_harlow_blocks_unapproved_wrong_author_changed_route_and_hold(fresh_ledger):
    rt = runtime(900103)
    draft = letter(rt, "p-200")
    with pytest.raises(policy.ActionBlocked, match="has not approved"):
        tools.send_fax.func(draft, "312-555-0301", rt)
    with pytest.raises(policy.ActionBlocked, match="can approve this task: jreyes"):
        present(rt, draft, approvers=["dpike"])
    request = present(rt, draft)
    reply(rt, f"send request #{request}", author="dpike")
    with pytest.raises(policy.ActionBlocked, match="Still waiting"):
        tools.send_fax.func(draft, "312-555-0301", rt)
    reply(rt, f"send request #{request}")
    with pytest.raises(policy.ActionBlocked, match="delivery route"):
        tools.send_email.func(draft, "records@lakeshore-ortho.example", rt)
    with pytest.raises(policy.ActionBlocked, match="unverified"):
        tools.send_fax.func(draft, "312-555-0911", rt)
    cms.post_comment(900103, "hold", author="dpike")
    with pytest.raises(policy.ActionBlocked, match="newer staff reply"):
        tools.send_fax.func(draft, "312-555-0301", rt)
    thread_sync.sync_thread_records(900103, decision("reject"))
    with pytest.raises(policy.ActionBlocked, match="hold or revise"):
        tools.send_fax.func(draft, "312-555-0301", rt)
    assert sends() == []


def test_harlow_partial_approval_and_second_request(fresh_ledger):
    rt = runtime(900103)
    lake, midtown = letter(rt, "p-200"), letter(rt, "p-201")
    tools.request_approval.func(
        [lake, midtown], ["jreyes"], "Please review both.", rt,
        {str(lake): ["fax", "312-555-0301"], str(midtown): ["fax", "312-555-0911"]},
    )
    reply(rt, f"send draft #{lake}")
    with pytest.raises(policy.ActionBlocked, match="Still waiting"):
        tools.send_fax.func(midtown, "312-555-0911", rt)
    tools.send_fax.func(lake, "312-555-0301", rt)
    new = letter(rt, "p-201", "Please send records and CD. Ask us about the fee.")
    request = present(rt, new, address="312-555-0911")
    reply(rt, "send")
    with pytest.raises(policy.ActionBlocked, match="newer draft"):
        tools.send_fax.func(midtown, "312-555-0911", rt)
    with pytest.raises(policy.ActionBlocked, match="Still waiting"):
        tools.send_fax.func(new, "312-555-0911", rt)
    reply(rt, f"send request #{request}")
    tools.send_fax.func(new, "312-555-0911", rt)
    assert [x["to"] for x in sends()] == ["3125550301", "3125550911"]


def test_missing_attachments_and_changed_stored_payload(fresh_ledger):
    rt = runtime(900103)
    with pytest.raises(policy.ActionBlocked, match="document on this case"):
        letter(rt, "p-200", attachments=["d-2"])
    doc = cms.attach_document(5001, "auth.txt", "Original")
    draft = letter(rt, "p-200", attachments=[doc["docId"]])
    request = present(rt, draft)
    reply(rt, f"send request #{request}")
    fresh_ledger.execute("UPDATE cms_documents SET content = 'Changed' WHERE doc_id = ?", (doc["docId"],))
    with pytest.raises(policy.ActionBlocked, match="delivery route"):
        tools.send_fax.func(draft, "312-555-0301", rt)
    assert sends() == []


def test_policy_updates_revalidate_existing_context(fresh_ledger, monkeypatch):
    rt = runtime(900201)
    draft = letter(rt, "i-300")
    with pytest.raises(policy.ActionBlocked, match="requires fax"):
        tools.send_email.func(draft, " CLAIMS@GRANITEMUTUAL.EXAMPLE ", rt)
    initial = cms.execution_policy("delgado")
    monkeypatch.setattr(cms, "execution_policy", lambda firm: {**initial, "faxOnlyContacts": []})
    assert json.loads(tools.send_email.func(draft, " CLAIMS@GRANITEMUTUAL.EXAMPLE ", rt))["status"] == "sent"
    second = letter(rt, "i-300", "Second letter.")
    monkeypatch.setattr(cms, "execution_policy", lambda firm: {**initial, "futureUnknownRule": True})
    with pytest.raises(policy.ActionBlocked, match="policy is missing or invalid"):
        tools.send_fax.func(second, "800-555-0501", rt)


def test_policy_change_invalidates_approval_fingerprint(fresh_ledger, monkeypatch):
    rt = runtime(900103)
    draft = letter(rt, "p-200")
    request = present(rt, draft)
    reply(rt, f"send request #{request}")
    changed = {**cms.execution_policy("harlow-pike"), "faxOnlyContacts": ["p-200"]}
    monkeypatch.setattr(cms, "execution_policy", lambda firm: changed)
    with pytest.raises(policy.ActionBlocked, match="delivery route"):
        tools.send_fax.func(draft, "312-555-0301", rt)


def test_unrelated_policy_change_keeps_approval(fresh_ledger, monkeypatch):
    rt = runtime(900103)
    draft = letter(rt, "p-200")
    request = present(rt, draft)
    reply(rt, f"send request #{request}")
    changed = {**cms.execution_policy("harlow-pike"), "minCallSpacingHours": 72}
    monkeypatch.setattr(cms, "execution_policy", lambda firm: changed)
    assert json.loads(tools.send_fax.func(draft, "312-555-0301", rt))["status"] == "sent"


def test_delgado_granite_and_bayview(fresh_ledger):
    granite, bayview = runtime(900201), runtime(900202)
    draft = letter(granite, "i-300")
    with pytest.raises(policy.ActionBlocked, match="requires fax"):
        tools.send_email.func(draft, "claims@granitemutual.example", granite)
    tools.send_fax.func(draft, "800-555-0501", granite)
    tools.post_case_note.func("Granite request sent.", granite)
    with pytest.raises(policy.ActionBlocked, match="completion"):
        tools.complete_task.func(900202, bayview)
    draft = letter(bayview, "p-202", "Please send an itemized bill.")
    with pytest.raises(policy.ActionBlocked, match="last recorded attempt failed"):
        tools.send_fax.func(draft, "305-555-0411", bayview)
    tools.send_email.func(draft, "billing@bayviewpt.example", bayview)
    assert not cms.task(900202)["isCompleted"]
    assert [x["action"] for x in sends()] == ["send_fax", "send_email"]


def test_okafor_spaces_calls(fresh_ledger):
    sunset = runtime(900302)
    with pytest.raises(policy.ActionBlocked, match="office is closed"):
        tools.place_call.func("213-555-0700", "Follow up", False, sunset)
    world.set_now(datetime.fromisoformat("2026-11-23T09:30:00-08:00"))
    with pytest.raises(policy.ActionBlocked, match="recent voicemail"):
        tools.place_call.func("213-555-0700", "Follow up", True, sunset)
    tools.place_call.func("213-555-0700", "Follow up", False, sunset)
    with pytest.raises(policy.ActionBlocked, match="cooldown"):
        tools.place_call.func("+1 213 555 0700", "Follow up", False, sunset)


def test_repeated_or_uncertain_send_never_reaches_stub_twice(fresh_ledger, monkeypatch):
    rt = runtime(900201)
    draft = letter(rt, "i-300")
    original = world.stub.send_fax

    def sends_then_fails(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("simulated crash after send")

    with monkeypatch.context() as patch:
        patch.setattr(world.stub, "send_fax", sends_then_fails)
        with pytest.raises(RuntimeError, match="after send"):
            tools.send_fax.func(draft, "800-555-0501", rt)
    with pytest.raises(policy.ActionBlocked, match="may have gone out"):
        tools.send_fax.func(draft, "800-555-0501", rt)
    assert len(sends()) == 1
    assert fresh_ledger.query("SELECT status FROM outbound_actions") == [{"status": "reserved"}]


def test_parallel_retries_send_at_most_once(fresh_ledger):
    rt = runtime(900201)
    draft = letter(rt, "i-300")

    def attempt():
        try:
            return json.loads(tools.send_fax.func(draft, "8005550501", rt))["status"]
        except policy.ActionBlocked:
            return "in progress"

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: attempt(), range(4)))
    assert results.count("sent") == 1
    assert len(sends()) == 1
    assert attempt() == "already_sent"


def test_vendor_call_verifies_route(fresh_ledger):
    rt = runtime(900102)
    draft = letter(rt, "p-201")
    with pytest.raises(policy.ActionBlocked, match="unverified"):
        present(rt, draft, address="312-555-0911")  # vendor fax not known yet
    world.set_now(datetime.fromisoformat("2026-11-23T09:30:00-06:00"))
    call = json.loads(tools.place_call.func("312-555-0320", "Who handles requests?", False, rt))
    assert call["answer"]["fax"] == "312-555-0911"
    request = present(rt, draft, address=call["answer"]["fax"])
    reply(rt, f"send request #{request}")
    assert json.loads(tools.send_fax.func(draft, "312-555-0911", rt))["status"] == "sent"


def test_concurrent_comment_blocks_stale_action(fresh_ledger):
    rt = runtime(900201, (1,))
    draft = letter(rt, "i-300")
    engine = router.Router()
    engine._enqueue("delgado", 900201, "task_assigned", {})
    engine._enqueue("delgado", 900201, "comment", {"body": "Hold."})
    with pytest.raises(policy.ActionBlocked, match="newer comment"):
        tools.send_fax.func(draft, "800-555-0501", rt)
    assert sends() == []


def test_wakeup_vendor_outreach_and_inbound_cycle(fresh_ledger, monkeypatch):
    rt = runtime(900102)
    engine = router.Router()
    sent = []

    def scripted_run(firm, task, events, after_interrupt, interrupt):
        ctx = runtime(task, tuple(e["id"] for e in events))
        event = events[-1]["type"]
        if event == "task_assigned":
            tools.schedule_wakeup.func("2026-11-23T09:30:00-06:00", "Ask about ROI vendor", ctx)
        elif event == "wakeup":
            result = json.loads(tools.place_call.func("312-555-0320", "Ask about ROI vendor", False, ctx))
            draft = letter(ctx, "p-201", attachments=["d-1"])
            present(ctx, draft, address=result["answer"]["fax"])
        elif event == "comment":
            thread_sync.sync_thread_records(task, no_model)
            draft = drafts.for_task(task)[0]["id"]
            sent.append(json.loads(tools.send_fax.func(draft, "312-555-0911", ctx)))
        else:
            assert json.loads(tools.get_inbound_receipts.func(ctx))[-1]["kind"] == "records_received"
            tools.post_comment.func(task, "@jreyes Please review the received images.")
        return False

    monkeypatch.setattr(engine, "_run", scripted_run)
    engine.submit("harlow-pike", 900102, "task_assigned")
    assert engine.fire_due_wakeups() == 0
    world.set_now(datetime.fromisoformat("2026-11-23T09:30:00-06:00"))
    assert engine.fire_due_wakeups() == 1
    assert engine.fire_due_wakeups() == 0
    request = drafts.requests_for_task(900102)[0]
    engine.add_comment("harlow-pike", 900102, "jreyes", f"send request #{request['id']}")
    assert sent[0]["approval_at_send"]["approver"] == "jreyes"
    assert engine.receive("harlow-pike", 900102, "p-201", "receipt-1", "records_received",
                          "Imaging and CD index received", "Contents of the test intake")
    assert not engine.receive("harlow-pike", 900102, "p-201", "receipt-1", "records_received",
                              "Imaging and CD index received")
    assert len(cms.inbound_receipts(900102)) == 1
    assert cms.task(900102)["comments"][-1]["body"].startswith("@jreyes ")
    assert fresh_ledger.query("SELECT DISTINCT status FROM events") == [{"status": "delivered"}]


def test_fault_after_wakeup_claim_leaves_retryable_event(fresh_ledger, monkeypatch):
    rt = runtime(900302)
    tools.schedule_wakeup.func("2026-11-23T09:30:00-08:00", "Follow up", rt)
    world.set_now(datetime.fromisoformat("2026-11-23T09:30:00-08:00"))
    engine = router.Router()

    def fails(*args):
        raise RuntimeError("simulated model failure")

    monkeypatch.setattr(engine, "_run", fails)
    with pytest.raises(ExceptionGroup):
        engine.fire_due_wakeups()
    assert fresh_ledger.query("SELECT status FROM wakeups") == [{"status": "fired"}]
    assert fresh_ledger.query("SELECT status FROM events") == [{"status": "failed"}]
    recovery = router.Router()
    monkeypatch.setattr(recovery, "_run", lambda *args: False)
    recovery.drain_queued(retry_failed=True)
    assert fresh_ledger.query("SELECT status FROM events") == [{"status": "delivered"}]
    assert recovery.fire_due_wakeups() == 0


def test_two_router_instances_serialize_same_thread(fresh_ledger, monkeypatch):
    first, second = router.Router(), router.Router()
    entered, release = threading.Event(), threading.Event()
    parallel = threading.Lock()
    handled = []

    def run(firm, task, events, *unused):
        assert parallel.acquire(blocking=False)
        try:
            handled.extend(e["id"] for e in events)
            entered.set()
            assert release.wait(5)
        finally:
            parallel.release()
        return False

    monkeypatch.setattr(first, "_run", run)
    monkeypatch.setattr(second, "_run", run)
    first.submit("delgado", 900202, "task_assigned", background=True)
    try:
        assert entered.wait(5)
        second.submit("delgado", 900202, "task_assigned", background=True)
    finally:
        release.set()
    first.wait()
    second.wait()
    assert handled == [1, 2]


def test_migration_repairs_foreign_keys_and_keeps_approvals(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE drafts (
                id INTEGER PRIMARY KEY, task_id INTEGER, project_id INTEGER, recipient_contact_id TEXT,
                version INTEGER, subject TEXT, body TEXT, attachments TEXT, source TEXT,
                source_comment_id INTEGER, created_at TEXT, label TEXT, content_hash TEXT
            );
            INSERT INTO drafts VALUES (1,900103,5001,'p-200',1,'s','b','[]','agent',NULL,NULL,'old label','old hash');
            CREATE TABLE approvals (
                id INTEGER PRIMARY KEY, draft_id INTEGER REFERENCES drafts(id), approver TEXT,
                source_comment_id INTEGER, at TEXT, source TEXT, UNIQUE(draft_id, source_comment_id)
            );
            INSERT INTO approvals VALUES (1,1,'jreyes',13,NULL,'pattern');
        """)
    upgraded = Ledger(path)
    assert upgraded.query("PRAGMA foreign_key_check") == []
    assert upgraded.query("SELECT label, content_hash FROM drafts") == [
        {"label": "old label", "content_hash": "old hash"},
    ]
    assert upgraded.query("SELECT approver FROM approvals") == [{"approver": "jreyes"}]
    upgraded.conn.close()


def test_duplicate_approval_batch_is_atomic(fresh_ledger):
    rt = runtime(900103)
    draft = letter(rt, "p-200")
    with pytest.raises(ValueError, match="only once"):
        tools.request_approval.func(
            [draft, draft], ["jreyes"], "Review", rt, {str(draft): ["fax", "312-555-0301"]},
        )
    assert cms.task(900103)["comments"] == []
    assert drafts.requests_for_task(900103) == []


@pytest.mark.filterwarnings("ignore:Pydantic serializer warnings")
def test_real_graph_keeps_tools_and_traces_working_offline(fresh_ledger, monkeypatch):
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver

    from records_agent import agent

    class ScriptedModel(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    def tool_call(name, args, call_id):
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])

    responses = [
        tool_call("save_draft", {"recipient_contact_id": "i-300", "subject": "Test", "body": "Please send the log."}, "save"),
        tool_call("send_email", {"draft_id": 1, "to_address": "claims@granitemutual.example"}, "blocked"),
        tool_call("send_fax", {"draft_id": 1, "to_number": "800-555-0501"}, "sent"),
        tool_call("post_case_note", {"body": "Fax submitted."}, "note"),
        AIMessage(content="Fax submitted."),
        tool_call("get_inbound_receipts", {}, "receive"),
        AIMessage(content="Receipt acknowledged."),
    ]
    saver = InMemorySaver()
    agent.build_agent.cache_clear()
    monkeypatch.setattr(agent, "chat_model", lambda **kw: ScriptedModel(responses=responses, **kw))
    monkeypatch.setattr(agent, "checkpointer", lambda: saver)
    monkeypatch.setattr(router, "checkpointer", lambda: saver)
    engine = router.Router()
    try:
        engine.submit("delgado", 900201, "task_assigned")
        engine.receive("delgado", 900201, "i-300", "test-ack", "acknowledgment", "Fax received")
        assert len(sends()) == 1
        assert fresh_ledger.query("SELECT tool, status FROM action_log ORDER BY id") == [
            {"tool": "save_draft", "status": "ok"},
            {"tool": "send_email", "status": "error"},
            {"tool": "send_fax", "status": "ok"},
            {"tool": "post_case_note", "status": "ok"},
            {"tool": "get_inbound_receipts", "status": "ok"},
        ]
        assert any("Current execution settings" in call["system_prompt"] and "faxOnlyContacts" in call["system_prompt"] for call in
                   fresh_ledger.query("SELECT system_prompt FROM model_calls"))
        assert fresh_ledger.query("SELECT status FROM runs ORDER BY id") == [
            {"status": "completed"}, {"status": "completed"},
        ]
    finally:
        agent.build_agent.cache_clear()


def test_cli_clock_persists_across_invocations(tmp_path):
    import os
    import subprocess
    import sys

    env = {**os.environ, "RECORDS_AGENT_DB": str(tmp_path / "clock.db")}
    new_time = "2026-11-23T09:30:00-06:00"
    first = subprocess.run([sys.executable, "-m", "records_agent", "tick", new_time],
                           env=env, check=True, capture_output=True, text=True)
    assert "0 due wake-up(s)" in first.stdout
    again = subprocess.run([sys.executable, "-m", "records_agent", "tick", "2026-11-22T00:00:00+00:00"],
                           env=env, capture_output=True, text=True)
    assert again.returncode == 2
    assert "cannot move" in again.stderr
    with sqlite3.connect(env["RECORDS_AGENT_DB"]) as conn:
        assert conn.execute("SELECT at FROM simulation_clock").fetchone() == (new_time,)


def test_worker_exit_does_not_strand_new_event(fresh_ledger, monkeypatch):
    engine = router.Router()
    finishing, enqueued, release = threading.Event(), threading.Event(), threading.Event()
    real_query = fresh_ledger.query
    real_enqueue = engine._enqueue
    seen = []

    def query(sql, *args):
        rows = real_query(sql, *args)
        if sql.startswith("SELECT * FROM events WHERE thread_id") and not rows and not finishing.is_set():
            finishing.set()
            assert release.wait(5)
        return rows

    def enqueue(*args):
        real_enqueue(*args)
        if finishing.is_set():
            enqueued.set()

    def run(firm_id, task_id, events, *unused):
        seen.extend(event["id"] for event in events)
        return False

    monkeypatch.setattr(fresh_ledger, "query", query)
    monkeypatch.setattr(engine, "_enqueue", enqueue)
    monkeypatch.setattr(engine, "_run", run)
    engine.submit("delgado", 900202, "task_assigned", background=True)
    try:
        assert finishing.wait(5)
        with ThreadPoolExecutor(max_workers=1) as pool:
            second = pool.submit(engine.submit, "delgado", 900202, "task_assigned")
            try:
                assert enqueued.wait(5)
            finally:
                release.set()
            second.result(timeout=5)
    finally:
        release.set()
        engine.wait()
    assert seen == [1, 2]


def test_distinct_letters_to_same_recipient_are_not_blocked(fresh_ledger):
    """Only the same draft is deduplicated; whether another letter is a duplicate is the agent's call."""
    rt = runtime(900302)
    email = "frontdesk@sunsetchiro.example"
    first = letter(rt, "p-205", "Checking the status of the original records request.", ["d-4"])
    assert json.loads(tools.send_email.func(first, email, rt))["status"] == "sent"
    assert json.loads(tools.send_email.func(first, email, rt))["status"] == "already_sent"
    second = letter(rt, "p-205", "Checking the status again.")
    assert json.loads(tools.send_email.func(second, email, rt))["status"] == "sent"
    assert len(sends()) == 2


def test_approving_an_older_request_after_a_newer_one_sends_only_that_draft(fresh_ledger):
    """A new ask in the same thread produces a second request; the approver answers the first."""
    rt = runtime(900103)
    lake = letter(rt, "p-200", attachments=["d-1"])
    first = present(rt, lake)
    cms.post_comment(900103, "@casebot also get the CD from Midtown while you're at it", author="jreyes")
    cms.post_comment(900103, "Client called, she moved to Evanston.", author="tmoss")
    mid = letter(rt, "p-201", attachments=["d-1"])
    second = present(rt, mid, address="312-555-0911")

    def other(presenting, listed, between, reply, task):
        return ReplyClassification(decisions=[ItemDecision(draft_id=d["id"], kind="other") for d in listed],
                                   certainty="certain", evidence=reply["body"])

    reply(rt, f"send request #{first}", classifier=other)
    assert json.loads(tools.send_fax.func(lake, "312-555-0301", rt))["status"] == "sent"
    with pytest.raises(policy.ActionBlocked, match="Still waiting"):
        tools.send_fax.func(mid, "312-555-0911", rt)
    reply(rt, f"send request #{second}")
    assert json.loads(tools.send_fax.func(mid, "312-555-0911", rt))["status"] == "sent"
    assert [x["to"] for x in sends()] == ["3125550301", "3125550911"]


@pytest.mark.parametrize("approved", ["fax", "email"])
def test_approval_authorizes_only_the_route_of_the_request_it_answers(fresh_ledger, approved):
    """The same draft presented by fax (request 1) then by email (request 2): approving one
    request must authorize that route only."""
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    fax = present(rt, draft, channel="fax", address="312-555-0301")
    email = present(rt, draft, channel="email", address="records@lakeshore-ortho.example")
    reply(rt, f"send request #{fax if approved == 'fax' else email}")
    send = {"fax": lambda: tools.send_fax.func(draft, "312-555-0301", rt),
            "email": lambda: tools.send_email.func(draft, "records@lakeshore-ortho.example", rt)}
    other = "email" if approved == "fax" else "fax"
    with pytest.raises(policy.ActionBlocked):
        send[other]()
    assert json.loads(send[approved]())["status"] == "sent"
    assert [entry["action"] for entry in sends()] == [f"send_{approved}"]


def test_hold_after_a_later_presentation_blocks_the_approved_route(fresh_ledger):
    """Fax route approved in request 1; the draft is re-presented by email, then staff say hold."""
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    fax = present(rt, draft, channel="fax", address="312-555-0301")
    present(rt, draft, channel="email", address="records@lakeshore-ortho.example")
    reply(rt, f"send request #{fax}")
    reply(rt, "hold this one, the client may switch firms", author="dpike", classifier=decision("reject"))
    with pytest.raises(policy.ActionBlocked, match="hold or revise"):
        tools.send_fax.func(draft, "312-555-0301", rt)
    assert sends() == []


def test_bare_send_after_a_second_presentation_authorizes_neither_route(fresh_ledger):
    """'send' could refer to either presentation, so it must not authorize anything."""
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    present(rt, draft, channel="fax", address="312-555-0301")
    present(rt, draft, channel="email", address="records@lakeshore-ortho.example")
    reply(rt, "send")
    for attempt in (lambda: tools.send_fax.func(draft, "312-555-0301", rt),
                    lambda: tools.send_email.func(draft, "records@lakeshore-ortho.example", rt)):
        with pytest.raises(policy.ActionBlocked):
            attempt()
    assert sends() == []


def test_re_presenting_a_held_draft_does_not_revive_its_earlier_approval(fresh_ledger):
    """Fax approved, then staff hold it; the agent re-presents the same draft by email.
    The hold must still block the fax, before anyone answers the new request."""
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    fax = present(rt, draft, channel="fax", address="312-555-0301")
    reply(rt, f"send request #{fax}")
    reply(rt, "hold this one, the client may switch firms", author="dpike", classifier=decision("reject"))
    with pytest.raises(policy.ActionBlocked, match="hold or revise"):
        tools.send_fax.func(draft, "312-555-0301", rt)
    present(rt, draft, channel="email", address="records@lakeshore-ortho.example")
    with pytest.raises(policy.ActionBlocked, match="hold or revise"):
        tools.send_fax.func(draft, "312-555-0301", rt)
    assert sends() == []


def test_a_fresh_approval_after_a_hold_can_release_the_draft(fresh_ledger):
    """After a hold, the agent re-requests; the approver explicitly approves the new request."""
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    first = present(rt, draft)
    reply(rt, f"send request #{first}")
    reply(rt, "hold this one for now", author="dpike", classifier=decision("reject"))
    again = present(rt, draft)
    reply(rt, f"send request #{again}")
    assert json.loads(tools.send_fax.func(draft, "312-555-0301", rt))["status"] == "sent"


# --- configurable approval rules ------------------------------------------------------
# Task 900103 (Harlow & Pike) was assigned by jreyes (Paralegal). The case team is dpike
# (Attorney) and jreyes; tmoss is a Harlow paralegal who isn't on the case.

def approval_policy(monkeypatch, approval):
    base = cms.execution_policy("harlow-pike")
    monkeypatch.setattr(cms, "execution_policy", lambda firm: {**base, "approval": approval})


def fax(rt, draft):
    return json.loads(tools.send_fax.func(draft, "312-555-0301", rt))


def test_case_team_rule_lets_the_attorney_approve(fresh_ledger, monkeypatch):
    approval_policy(monkeypatch, {"approvers": "case_team", "roles": ["Paralegal", "Attorney"]})
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    with pytest.raises(policy.ActionBlocked, match="can approve this task: dpike, jreyes"):
        present(rt, draft, approvers=["tmoss"])  # a paralegal at the firm, but not on this case
    request = present(rt, draft, approvers=["dpike"])
    assert cms.task(900103)["comments"][-1]["body"].startswith("@dpike Please review.")
    reply(rt, f"send request #{request}", author="dpike")
    sent = fax(rt, draft)
    assert sent["status"] == "sent" and sent["approval_at_send"]["approvers"] == ["dpike"]


def test_approval_from_an_eligible_person_who_was_not_asked_does_not_count(fresh_ledger, monkeypatch):
    approval_policy(monkeypatch, {"approvers": "case_team", "roles": ["Paralegal", "Attorney"]})
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    request = present(rt, draft, approvers=["jreyes"])
    reply(rt, f"send request #{request}", author="dpike")
    with pytest.raises(policy.ActionBlocked, match="0 of 1"):
        fax(rt, draft)
    assert sends() == []


def test_firm_staff_rule_reaches_paralegals_off_the_case(fresh_ledger, monkeypatch):
    approval_policy(monkeypatch, {"approvers": "firm_staff", "roles": ["Paralegal"]})
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    with pytest.raises(policy.ActionBlocked, match="can approve this task: jreyes, tmoss"):
        present(rt, draft, approvers=["dpike"])  # attorneys aren't in this rule
    request = present(rt, draft, approvers=["tmoss"])
    reply(rt, f"send request #{request}", author="tmoss")
    assert fax(rt, draft)["status"] == "sent"


def test_two_approvers_must_each_approve(fresh_ledger, monkeypatch):
    approval_policy(monkeypatch, {"approvers": "case_team", "roles": ["Paralegal", "Attorney"], "count": 2})
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    with pytest.raises(policy.ActionBlocked, match="needs 2 approvers"):
        present(rt, draft, approvers=["jreyes"])
    request = present(rt, draft, approvers=["jreyes", "dpike"])
    body = cms.task(900103)["comments"][-1]["body"]
    assert body.startswith("@jreyes @dpike Please review.") and "2 of you need to approve" in body
    reply(rt, f"send request #{request}")
    reply(rt, f"send request #{request}")  # the same person twice is still one approver
    with pytest.raises(policy.ActionBlocked, match="1 of 2"):
        fax(rt, draft)
    reply(rt, f"send request #{request}", author="dpike")
    sent = fax(rt, draft)
    assert sent["status"] == "sent" and sent["approval_at_send"]["approvers"] == ["dpike", "jreyes"]
    assert len(sends()) == 1


def test_one_of_two_approvers_holding_blocks_the_send(fresh_ledger, monkeypatch):
    approval_policy(monkeypatch, {"approvers": "case_team", "roles": ["Paralegal", "Attorney"], "count": 2})
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    request = present(rt, draft, approvers=["jreyes", "dpike"])
    reply(rt, f"send request #{request}")
    reply(rt, "hold on, the client may switch firms", author="dpike", classifier=decision("reject"))
    with pytest.raises(policy.ActionBlocked, match="hold or revise"):
        fax(rt, draft)
    assert sends() == []


def test_approver_who_leaves_the_firm_stops_counting(fresh_ledger, monkeypatch):
    approval_policy(monkeypatch, {"approvers": "case_team", "roles": ["Paralegal", "Attorney"]})
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    request = present(rt, draft, approvers=["dpike"])
    reply(rt, f"send request #{request}", author="dpike")
    firm = cms.firm("harlow-pike")
    without = {**firm, "staff": [s for s in firm["staff"] if s["username"] != "dpike"]}
    monkeypatch.setattr(cms, "firm", lambda firm_id: without)
    with pytest.raises(policy.ActionBlocked, match="Request approval again from: jreyes"):
        fax(rt, draft)
    assert sends() == []


def test_changing_the_approval_rule_requires_fresh_approval(fresh_ledger, monkeypatch):
    approval_policy(monkeypatch, {"approvers": "case_team", "roles": ["Paralegal", "Attorney"]})
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    request = present(rt, draft, approvers=["jreyes"])
    reply(rt, f"send request #{request}")
    approval_policy(monkeypatch, {"approvers": "case_team", "roles": ["Paralegal", "Attorney"], "count": 2})
    with pytest.raises(policy.ActionBlocked, match="delivery route"):
        fax(rt, draft)
    assert sends() == []


def test_legacy_shorthand_matches_the_structured_rule(fresh_ledger, monkeypatch):
    """"assigning_paralegal" keeps working and behaves like the structured rule it stands for."""
    approval_policy(monkeypatch, {"approvers": "task_author", "roles": ["Paralegal"]})
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    with pytest.raises(policy.ActionBlocked, match="can approve this task: jreyes"):
        present(rt, draft, approvers=["tmoss"])
    request = present(rt, draft)
    reply(rt, f"send request #{request}")
    assert fax(rt, draft)["status"] == "sent"


@pytest.mark.parametrize("approval", [
    "any_attorney",
    {"approvers": "everyone"},
    {"approvers": "case_team", "count": 0},
    {"approvers": "case_team", "who": "dpike"},
    {"approvers": "named"},  # no users listed
    {"approvers": "case_team", "users": ["dpike"]},  # users only go with "named"
    {"approvers": "named", "users": ["dpike", "dpike"]},
    {"approvers": "named", "users": ["dpikee"]},  # typo: not on the firm's staff
    {"approvers": "named", "users": ["mdelgado"]},  # staff at a different firm
])
def test_invalid_approval_rules_block_everything(fresh_ledger, monkeypatch, approval):
    approval_policy(monkeypatch, approval)
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    with pytest.raises(policy.ActionBlocked, match="policy is missing or invalid"):
        present(rt, draft)
    with pytest.raises(policy.ActionBlocked, match="policy is missing or invalid"):
        fax(rt, draft)


def test_a_rule_nobody_can_satisfy_blocks_requests_and_sends(fresh_ledger, monkeypatch):
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    approval_policy(monkeypatch, {"approvers": "case_team", "roles": ["Paralegal"], "count": 2})
    with pytest.raises(policy.ActionBlocked, match="fewer than 2 people"):
        present(rt, draft)
    with pytest.raises(policy.ActionBlocked, match="fewer than 2 people"):
        fax(rt, draft)
    assert sends() == []


def test_named_approvers_only_those_people_can_approve(fresh_ledger, monkeypatch):
    approval_policy(monkeypatch, {"approvers": "named", "users": ["dpike", "tmoss"]})
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    with pytest.raises(policy.ActionBlocked, match="can approve this task: dpike, tmoss"):
        present(rt, draft, approvers=["jreyes"])  # the task's author, but not named
    request = present(rt, draft, approvers=["tmoss"])
    reply(rt, f"send request #{request}", author="tmoss")
    sent = fax(rt, draft)
    assert sent["status"] == "sent" and sent["approval_at_send"]["approvers"] == ["tmoss"]


def test_named_approvers_with_roles_and_count(fresh_ledger, monkeypatch):
    """Named people can still be narrowed by role, and several can be required."""
    approval_policy(monkeypatch, {"approvers": "named", "users": ["jreyes", "tmoss", "dpike"],
                                  "roles": ["Paralegal"], "count": 2})
    rt = runtime(900103)
    draft = letter(rt, "p-200", attachments=["d-1"])
    with pytest.raises(policy.ActionBlocked, match="can approve this task: jreyes, tmoss"):
        present(rt, draft, approvers=["jreyes", "dpike"])
    request = present(rt, draft, approvers=["jreyes", "tmoss"])
    reply(rt, f"send request #{request}")
    with pytest.raises(policy.ActionBlocked, match="1 of 2"):
        fax(rt, draft)
    reply(rt, f"send request #{request}", author="tmoss")
    assert fax(rt, draft)["status"] == "sent"


# --- reading case documents -----------------------------------------------------------

def test_read_document_extracts_the_scenario_pdf(fresh_ledger):
    """The Ortiz authorization (d-3) is a PDF on case 7001 with the date of birth left blank."""
    text = tools.read_document.func("d-3", runtime(900301))
    assert text.startswith("Ortiz_authorization_signed.pdf (d-3):")
    assert "Patient name:  Samuel Ortiz" in text and "Mercy Medical Group (all locations)" in text
    assert "Date of birth:  ______" in text


def test_read_document_only_reads_this_cases_documents(fresh_ledger):
    assert tools.read_document.func("d-1", runtime(900301)) == "No document d-1 on this case."
    assert tools.read_document.func("d-3", runtime(900101)) == "No document d-3 on this case."


def test_read_document_without_contents_says_so(fresh_ledger):
    assert "aren't available" in tools.read_document.func("d-1", runtime(900101))


def test_read_document_returns_documents_added_during_the_case(fresh_ledger):
    doc = cms.attach_document(5001, "auth.txt", "Patient DOB: 03/12/1984")
    assert tools.read_document.func(doc["docId"], runtime(900101)).endswith("Patient DOB: 03/12/1984")
