"""Snapshot what each firm's policy and data resolve to, so a change can be diffed for regressions.

Usage (from the repo root):
    uv run python .claude/skills/firm-requirements/scripts/snapshot_firms.py before.json
    ... make the change ...
    uv run python .claude/skills/firm-requirements/scripts/snapshot_firms.py after.json
    diff <(python3 -m json.tool before.json) <(python3 -m json.tool after.json)

For firms that existed before, any difference under "firms" or "tasks" is a regression to explain.
A new firm only adds keys. "contact_search" shows what every firm's agent sees in search_contacts
(contacts are shared across firms). Uses a throwaway database; never touches var/.
"""
import hashlib
import json
import os
import sys
import tempfile

os.environ["RECORDS_AGENT_DB"] = os.path.join(tempfile.mkdtemp(), "snapshot.db")

from records_agent import cms, policy  # noqa: E402
from records_agent.config import POLICY_DIR  # noqa: E402
from records_agent.context import TaskContext  # noqa: E402

FINGERPRINT_KEYS = ("approval", "faxOnlyContacts")  # keep in sync with policy.approved_payload


def firm_snapshot(firm_id: str) -> dict:
    try:
        rules = policy.load_rules(firm_id)
    except policy.ActionBlocked as exc:
        return {"rules": f"blocked: {exc}"}
    fingerprint = {k: v for k, v in rules.items() if k in FINGERPRINT_KEYS}
    return {
        "rules": rules,
        "fingerprint_policy_sha": hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest(),
        "firm_record": cms.firm(firm_id),
    }


def task_snapshot(task: dict) -> dict | None:
    project = cms.project(task["projectId"])
    if project is None:
        return None
    firm_id = project["firmId"]
    ctx = TaskContext(firm_id, project["projectId"], task["noteId"], f"{firm_id}:{task['noteId']}", ())
    try:
        rule = policy.approval_rule(policy.load_rules(firm_id))
        eligible = sorted(policy.eligible_approvers(ctx, rule)) if rule else None
    except policy.ActionBlocked as exc:
        eligible = f"blocked: {exc}"
    return {"firm": firm_id, "eligible_approvers": eligible,
            "project_contacts": [c["personId"] for c in project["contacts"]]}


def main(path: str) -> None:
    with_policy = {p.stem for p in POLICY_DIR.glob("*.json")}
    firms = sorted({f["firmId"] for f in cms.firms()} | with_policy)
    out = {
        "firms": {firm: firm_snapshot(firm) for firm in firms},
        "tasks": {str(t["noteId"]): s for t in cms._seed("tasks") if (s := task_snapshot(t))},
        "contact_search": {q: [c["personId"] for c in cms.search_contacts(q)]
                           for q in ("records", "insurance", "mutual", "orthopedic", "imaging")},
    }
    with open(path, "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True, default=str)
    print(f"{len(firms)} firms, {len(out['tasks'])} tasks -> {path}")


if __name__ == "__main__":
    main(sys.argv[1])
