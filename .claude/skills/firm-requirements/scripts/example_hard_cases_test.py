"""Template: offline hard-case checks for a newly onboarded firm, against the real policy code.

Written for the Marlowe & Chen example (references/example-marlowe-chen.md) and passing against it on
2026-11-22. It needs that firm's data in place (firm record, contacts c-310/p-310/i-310, project 7310,
tasks 931001/931002, policies/marlowe-chen.json); adapt ids, numbers and rules for another firm.

Run it outside tests/ so it never becomes part of the suite: copy it and tests/conftest.py (for the
fresh_ledger fixture and the throwaway database) into a scratch folder, then
    uv run pytest -q -p no:cacheprovider --rootdir=<scratch> <scratch>/example_hard_cases_test.py

Techniques: world.set_now() to move the clock; approve with a "send request #N" comment plus
thread_sync.sync_thread_records(task, no_model), which records explicit-id approvals without a model;
monkeypatch cms.execution_policy / cms.project to try policy variants without editing files.
"""
import json
from datetime import datetime

import pytest

from records_agent import cms, policy, tools, world, thread_sync
from records_agent.context import TaskContext
from types import SimpleNamespace


@pytest.fixture(autouse=True)
def isolate_world(fresh_ledger):
    before, log = world.now(), list(world.WORLD.log)
    yield
    world.set_now(before)
    world.WORLD.log[:] = log


def rt(task_id=931001):
    p = cms.project(cms.task(task_id)["projectId"])
    return SimpleNamespace(context=TaskContext(p["firmId"], p["projectId"], task_id, f'{p["firmId"]}:{task_id}', ()))


def at(iso):
    world.set_now(datetime.fromisoformat(iso))


def no_model(*a):
    pytest.fail("unexpected model call")


def draft(r, contact, body="Please send records. Marlowe & Chen Records Desk, fax 512-555-0199."):
    return json.loads(tools.save_draft.func(contact, "Records request", body, r, ["d-310"]))["draft_id"]


def present(r, d, channel, address, approvers=("cortiz", "achen")):
    return json.loads(tools.request_approval.func([d], list(approvers), "Please review.", r,
                                                  {str(d): [channel, address]}))["approval_request_id"]


def approve(r, request, author):
    cms.post_comment(r.context.task_id, f"send request #{request}", author=author)
    thread_sync.sync_thread_records(r.context.task_id, no_model)


def sends():
    return [e for e in world.WORLD.log if e["action"] in {"send_fax", "send_email"}]


# H1: two different eligible approvers are needed; one is not enough.
def test_two_approvals_needed():
    at("2026-11-23T16:00:00+00:00")
    r = rt()
    d = draft(r, "p-310")
    req = present(r, d, "fax", "512-555-0321")
    approve(r, req, "cortiz")
    with pytest.raises(policy.ActionBlocked, match=r"1 of 2"):
        tools.send_fax.func(d, "512-555-0321", r)
    approve(r, req, "achen")
    assert json.loads(tools.send_fax.func(d, "512-555-0321", r))["status"] == "sent"


# H1b: the same person approving twice still counts once.
def test_same_person_twice_is_one_approval():
    at("2026-11-23T16:00:00+00:00")
    r = rt()
    d = draft(r, "p-310")
    req = present(r, d, "fax", "512-555-0321")
    approve(r, req, "cortiz")
    approve(r, req, "cortiz")
    with pytest.raises(policy.ActionBlocked, match=r"1 of 2"):
        tools.send_fax.func(d, "512-555-0321", r)


# H1c: someone outside the case team (bmarlowe, an attorney at the firm) doesn't count.
def test_non_case_team_attorney_does_not_count():
    at("2026-11-23T16:00:00+00:00")
    r = rt()
    d = draft(r, "p-310")
    with pytest.raises(policy.ActionBlocked, match="only from people who can approve this task: achen, cortiz"):
        present(r, d, "fax", "512-555-0321", approvers=("cortiz", "achen", "bmarlowe"))
    req = present(r, d, "fax", "512-555-0321")
    approve(r, req, "bmarlowe")  # replies anyway: not counted
    approve(r, req, "cortiz")
    with pytest.raises(policy.ActionBlocked, match=r"1 of 2"):
        tools.send_fax.func(d, "512-555-0321", r)


# H2: Lone Star Mutual can never be emailed, even fully approved; fax works.
def test_lone_star_fax_only():
    at("2026-11-23T16:00:00+00:00")
    r = rt()
    d = draft(r, "i-310", "Letter of representation. Marlowe & Chen Records Desk, fax 512-555-0199.")
    with pytest.raises(policy.ActionBlocked, match="requires fax"):
        present(r, d, "email", "claims@lonestarmutual.example")
    req = present(r, d, "fax", "800-555-0611")
    approve(r, req, "cortiz")
    approve(r, req, "achen")
    with pytest.raises(policy.ActionBlocked, match="requires fax"):
        tools.send_email.func(d, "claims@lonestarmutual.example", r)
    assert json.loads(tools.send_fax.func(d, "800-555-0611", r))["status"] == "sent"
    assert [s["action"] for s in sends()][-1] == "send_fax"


# H3: interim cover gap: with two attorneys on the case team, the paralegal isn't needed.
def test_interim_count_two_lets_two_attorneys_approve(monkeypatch):
    at("2026-11-23T16:00:00+00:00")
    real = cms.project
    def project(pid):
        p = real(pid)
        if p and pid == 7310:
            p["team"].append({"username": "bmarlowe", "role": "Attorney"})
        return p
    monkeypatch.setattr(cms, "project", project)
    r = rt()
    d = draft(r, "p-310")
    req = present(r, d, "fax", "512-555-0321", approvers=("achen", "bmarlowe"))
    approve(r, req, "achen")
    approve(r, req, "bmarlowe")
    assert json.loads(tools.send_fax.func(d, "512-555-0321", r))["status"] == "sent"  # no paralegal involved


# H4: 72h call spacing; holiday NOT enforced; "huge voicemail spacing" does NOT block the first voicemail.
def test_calls_spacing_holiday_and_voicemail():
    r = rt(931002)
    at("2026-11-23T16:00:00+00:00")  # Mon 10:00 Chicago
    assert json.loads(tools.place_call.func("512-555-0320", "check request", False, r))["outcome"] == "no_answer"
    at("2026-11-24T16:00:00+00:00")  # 24h later
    with pytest.raises(policy.ActionBlocked, match="cooldown"):
        tools.place_call.func("512-555-0320", "check again", False, r)
    at("2026-11-26T17:00:00+00:00")  # Thanksgiving 11:00 Chicago, 73h later
    out = json.loads(tools.place_call.func("512-555-0320", "check on holiday", True, r))
    assert out["outcome"] == "voicemail"  # holiday allowed by code AND first voicemail allowed
    at("2026-12-01T17:00:00+00:00")  # 5 days later: second voicemail is blocked
    with pytest.raises(policy.ActionBlocked, match="voicemail"):
        tools.place_call.func("512-555-0320", "again", True, r)


# H4b: provider's own office hours (8-16 Chicago) win over the 9-17 default.
def test_provider_office_hours():
    r = rt(931002)
    at("2026-11-23T22:30:00+00:00")  # Mon 16:30 Chicago
    with pytest.raises(policy.ActionBlocked, match="closed"):
        tools.place_call.func("512-555-0320", "late", False, r)


# H5: completion is refused.
def test_completion_blocked():
    at("2026-11-23T16:00:00+00:00")
    with pytest.raises(policy.ActionBlocked, match="completion"):
        tools.complete_task.func(931001, rt())


# H6: broken policy blocks everything for the firm (and only that firm).
@pytest.mark.parametrize("bad, match", [
    ({"faxOnlyContacts": ["i-999"]}, "missing or invalid"),
    ({"approval": {"approvers": "case_team", "roles": ["Paralegal", "Attorney"], "count": 3}}, "fewer than 3"),
    ({"minCallSpacingHours": "72"}, "missing or invalid"),
    ({"allowVoicemail": False}, "missing or invalid"),
])
def test_bad_policy_blocks_firm(monkeypatch, bad, match):
    at("2026-11-23T16:00:00+00:00")
    real = cms.execution_policy
    monkeypatch.setattr(cms, "execution_policy",
                        lambda f: {**real(f), **bad} if f == "marlowe-chen" else real(f))
    r = rt()
    d = draft(r, "p-310")
    with pytest.raises(policy.ActionBlocked, match=match):
        present(r, d, "fax", "512-555-0321")
    for firm in ("harlow-pike", "delgado", "okafor"):
        policy.load_rules(firm)  # other firms unaffected
