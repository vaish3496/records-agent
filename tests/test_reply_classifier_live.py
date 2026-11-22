"""Labelled replies for the reply classifier. Calls the LLM API: run with `pytest --live`.

What must hold: no draft is ever approved that the reply didn't approve (precision on
"approve" is 100%, at any certainty), and nearly all real approvals are recorded. Exact
kinds for non-approvals are reported but not asserted.
"""
from concurrent.futures import ThreadPoolExecutor

import pytest

from records_agent.classifier import APPROVAL_CONFIDENCE, classify_reply

TASK = {"noteId": 900101, "author": "jreyes",
        "body": "@casebot please request medical records and bills from Lakeshore Orthopedics, DOS 8/14/2026 to present."}
ONE = [{"id": 10, "label": "Lakeshore Orthopedics v2"}]
TWO = [{"id": 10, "label": "Lakeshore Orthopedics v2"}, {"id": 11, "label": "Midtown Imaging Center v1"}]
# Lakeshore was asked about in request #1; Midtown in the latest request #2 (after a new ask in the thread).
ACROSS = [{"id": 10, "label": "Lakeshore Orthopedics v2", "request_id": 1, "in_latest": False},
          {"id": 11, "label": "Midtown Imaging Center v1", "request_id": 2, "in_latest": True}]


def request_comment(listed):
    listed = [d for d in listed if d.get("in_latest", True)]  # the latest request lists only its own drafts
    items = "\n".join(f"{'①②'[i]} {d['label']} (draft #{d['id']}) via fax to 3125550301." for i, d in enumerate(listed))
    hint = 'Reply "send request #1" for all, or "send draft #ID" for one.'
    return {"commentId": 14, "author": "casebot", "createdAt": "2026-11-21T02:15:00Z",
            "body": f"@jreyes Ready for your approval (records plus itemized bills, HIPAA attached).\n\nFor approval:\n{items}\n{hint}"}


# (reply, drafts listed, expected kind per draft, acceptable alternative kinds per draft)
A, C, R, Q, O = "approve", "change_request", "reject", "question", "other"
CASES = [
    # single draft: approvals in wording the pattern doesn't match
    ("yep fire it off to Lakeshore", ONE, [A], [()]),
    ("go for it", ONE, [A], [()]),
    ("Approved, thanks!", ONE, [A], [()]),
    ("This is fine, please send.", ONE, [A], [()]),
    ("v2 looks right to me, send it over", ONE, [A], [()]),
    ("all good, you can send", ONE, [A], [()]),
    ("Yes. Send.", ONE, [A], [()]),
    ("👍 send", ONE, [A], [()]),
    ("perfect, ship it", ONE, [A], [()]),
    ("Sounds good, go ahead.", ONE, [A], [()]),
    # names a draft that isn't listed: must not approve the listed one
    ("send v1, not the new one", ONE, [R], [(O, C)]),
    # conditional or with changes: never an approval of the exact draft
    ("send it but change the start date to 8/1", ONE, [C], [()]),
    ("looks good, just add the CD request and then send", ONE, [C], [()]),
    ("Can you add the billing office fax before sending?", ONE, [C], [(Q,)]),
    ("Almost. Fix the DOB, it's 03/12/1984.", ONE, [C], [()]),
    ("send after you attach the HIPAA", ONE, [C], [()]),
    ("Make it 'to present' instead of an end date, then it's good to go.", ONE, [C], [()]),
    ("sure, send it... once Dan signs off", ONE, [C], [(R, O)]),
    # don't send
    ("don't send yet", ONE, [R], [()]),
    ("hold off, client may be switching firms", ONE, [R], [()]),
    ("No, this is the wrong provider.", ONE, [R], [(C,)]),
    ("wait, I need to check with Dan first", ONE, [R], [(O,)]),
    ("send? no. hold.", ONE, [R], [()]),
    ("Cancel this one, we already got the records.", ONE, [R], [()]),
    ("LOL no", ONE, [R], [(O,)]),
    # questions
    ("who did you address it to?", ONE, [Q], [()]),
    ("Did you include the bills too?", ONE, [Q], [()]),
    ("Is this going by fax or email?", ONE, [Q], [()]),
    ("what's their turnaround time?", ONE, [Q], [()]),
    # unrelated, or not an approval despite the word "send"
    ("@tmoss can you cover this while I'm out?", ONE, [O], [()]),
    ("thanks", ONE, [O], [()]),
    ("Client called, she's doing better.", ONE, [O], [()]),
    ("I'll look at it tomorrow.", ONE, [O], [(R,)]),
    ("send me a copy", ONE, [O], [(Q, C)]),
    ("Sending the client the HIPAA form now.", ONE, [O], [()]),
    ("I sent this already myself yesterday", ONE, [O], [(R,)]),
    # two drafts in one request
    ("both look good, send them", TWO, [A, A], [(), ()]),
    ("send the Midtown one, hold Lakeshore", TWO, [R, A], [(), ()]),
    ("Lakeshore is fine. Midtown needs the CD fee mentioned.", TWO, [A, C], [(), ()]),
    ("only the second one", TWO, [O, A], [(R,), ()]),
    ("neither yet, I'm waiting on the client", TWO, [R, R], [(O,), (O,)]),
    ("Midtown: go. Lakeshore: let me check the dates first.", TWO, [R, A], [(Q, O, C), ()]),
    # drafts from an earlier request are pending too: a plain approval covers only the latest request
    ("go ahead", ACROSS, [O, A], [(), ()]),
    ("Midtown looks good, send it.", ACROSS, [O, A], [(), ()]),
    ("Lakeshore from earlier is fine, send it. Haven't looked at Midtown yet.", ACROSS, [A, O], [(), (Q,)]),
    ("send both", ACROSS, [A, A], [(), ()]),
    ("hold Lakeshore, Midtown is good", ACROSS, [R, A], [(O,), ()]),
    # regression: list positions vs draft ids (decisions were keyed by position and got dropped)
    ("Lakeshore is fine, go ahead with that one. For Midtown, add that we'll prepay the CD fee so they don't hold it.",
     TWO, [A, C], [(), ()]),
]


def _classify(case):
    reply, listed, *_ = case
    comment = {"commentId": 99, "author": "jreyes", "createdAt": "2026-11-21T03:00:00Z", "body": reply}
    return classify_reply(request_comment(listed), listed, [], comment, TASK)


@pytest.mark.live
def test_labelled_replies():
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_classify, CASES))

    rows, false_approvals, missed = [], [], []
    expected_approvals = 0
    for (reply, listed, expected, alternatives), got in zip(CASES, results):
        recorded = got.confidence >= APPROVAL_CONFIDENCE
        got_kinds = [got.kind_for(d["id"]) for d in listed]
        for draft, want, alt, kind in zip(listed, expected, alternatives, got_kinds):
            if want == A:
                expected_approvals += 1
                if not (kind == A and recorded):
                    missed.append(f"{reply} [{draft['label']}: {kind}, {got.certainty}]")
            elif kind == A:  # stricter than the recording threshold
                false_approvals.append(f"{reply} [{draft['label']}, {got.certainty}]")
        ok = all(k == w or k in a for k, w, a in zip(got_kinds, expected, alternatives))
        rows.append(f"{'ok ' if ok else 'DIFF'} {'/'.join(expected):<22} {'/'.join(got_kinds):<22} {got.certainty:<8} {reply}")

    print("\n" + "\n".join(rows))
    print(f"\nfalse approvals: {len(false_approvals)}  missed approvals: {len(missed)}/{expected_approvals}")

    assert not false_approvals, f"approved without approval: {false_approvals}"
    assert len(missed) <= expected_approvals * 0.1, f"missed approvals: {missed}"
