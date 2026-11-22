# Records Request Agent

Casebot is a records-request teammate for three fictional personal injury firms. It works from a Filevine-shaped task, case file, comment thread, and outreach history. It finds a delivery route, drafts the request, asks for approval where required, and resumes when staff reply, records arrive, or a follow-up is due.

## Review the submission

1. **[Open the final v3 replay](results_viewer/v3_realtime_replay/index.html).** Open this file from a local checkout in your browser and keep the adjacent `data.js` in place. The viewer includes all six assignment tasks, model inputs, tool results, draft versions, approvals, and simulated actions. It runs without a model key, SQLite database, or server.
2. **[Read the design](docs/architecture.md).** Covers the policy boundary, approval and retry mechanics, persistent memory, and how a firm changes its requirements.
3. **[Walk through a new firm](docs/onboarding_castillo_brandt.md).** The Castillo & Brandt pilot shows how an insurer-specific approval rule, a voicemail ban, and closure dates were added and evaluated. The [pilot viewer](results_viewer/castillo_brandt_pilot/index.html) preserves that experiment. The current three-firm runtime uses the original schema.

| Firm | Code-enforced controls | What to look for in v3 |
| --- | --- | --- |
| Harlow & Pike | The assigning paralegal must approve the saved letter and delivery route. | **900101** revises the date range after a staff hold and waits for fresh approval. **900102** calls Midtown to find its records vendor, then asks for approval. |
| Delgado Law | Granite Mutual is fax-only. The agent cannot close tasks. | **900201** sends autonomously and logs case notes. **900202** avoids a dead fax and keeps the task open even though the task asks to close it. |
| Okafor Injury Group | At least 48 hours between calls to the same provider and seven days between voicemails. | **900301** asks the case paralegal for missing information before sending. **900302** sends an FYI to the case paralegal and spaces follow-up around prior outreach. |

V3 recorded **24 agent runs, 8 simulated sends, and 12 calls**. Okafor’s case paralegal was the sole recipient on **7 of 7 notifications in v3** and **21 of 21 across v1–v3**. Delgado used the project case feed for **all 7 v3 updates**. The [replay report](docs/v3_realtime_replay.md#notification-audit) gives the scoring unit, expected recipients, and observed mention-style slips.

## Design choices

- **Enforce the conditions for consequential actions in shared tools.** JSON policies describe who can approve, where a send may go, and what the firm allows. The tools recheck current policy and case state before dispatch, calls, and completion.
- **Use firm guidance for communication and judgment.** The same agent reasons about who owns a case, whether anyone needs to act, and when to follow up. These decisions use the case team, thread, skills, and firm memory. Changing a communication preference usually takes a memory edit. We measure the behavior on replays and use failures to decide whether a particular rule needs a stronger guarantee.
- **Keep long-running work in durable state.** Each task has a checkpointed thread. SQLite keeps drafts, approvals, queued events, receipts, wake-ups, and send reservations. The agent can resume days later and inspect what actually happened.
- **Learn preferences with review and an audit trail.** The agent can propose a firm-wide preference through a tool that calls a separate memory curator model. The curator can apply it, reject it, or save it as case-specific knowledge. The next model call sees an updated memory snapshot and a diff, which appears in the viewer timeline. Destination research and drafting subagents are also configured. The exported runs show the main agent using the tools directly.

## Run locally

Use Python 3.13+ and `uv`. The tests use scripted model responses and the local stubs. The [test status](docs/architecture.md#verification) records the committed baseline and the v3 worktree.

```sh
uv sync --locked
uv run --locked pytest -m "not live"
```

To run a new simulation, set `OPEN_ROUTER_API_KEY` or `ANTHROPIC_API_KEY` in your environment or a root `.env` file. When both are set, Anthropic is used. `RECORDS_AGENT_MODEL` and `RECORDS_AGENT_FAST_MODEL` override the defaults listed in [config.py](src/records_agent/config.py). Event processing calls the configured model. Fax, email, calls, and CMS writes in this simulation use local stubs.

```sh
demo_dir="$(mktemp -d)"
export RECORDS_AGENT_DB="$demo_dir/records-agent.db"

uv run --locked python -m records_agent run 900102
uv run --locked python -m records_agent tick 2026-11-23T09:30:00-06:00
# Use the exact approval request ID printed by the agent.
uv run --locked python -m records_agent comment 900102 jreyes "send request #1"
uv run --locked python -m records_agent inbound 900102 p-201 receipt-1 records_received "Imaging and CD index received"
uv run --locked python -m records_agent viewer
```

The viewer prints a local URL. Use `report 900102` to print the task history in the terminal or `drain --retry-failed` to retry an event already in the ledger. The v3 replay streams historical events at their original times. The commands above start from the assignment’s supplied snapshot, where some comments and outreach are already in the past.

## Repository guide

| Path | Contents |
| --- | --- |
| [`assignment_text.md`](assignment_text.md) and [`FILEVINE_PRIMER.md`](FILEVINE_PRIMER.md) | Assignment and case-management model |
| [`data/`](data/) and [`stubs/`](stubs/) | Fictional assignment fixtures, scenario overlays, and simulated outside actions |
| [`policies/`](policies/) and [`skills/`](skills/) | Firm execution settings and reusable agent playbooks |
| [`src/records_agent/`](src/records_agent/) and [`tests/`](tests/) | Runtime, tools, ledger, viewer, and regressions |
| [`firm-requirements` skill](.claude/skills/firm-requirements/SKILL.md) | Maintainer workflow for onboarding firms and changing their requirements |
| [`results_viewer/`](results_viewer/README.md) | Standalone replay and pilot exports |
