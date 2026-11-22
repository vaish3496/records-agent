# Records Request Agent design

Casebot works one records-request task at a time. A checkpointed agent reads the case and decides how to proceed. Shared tools enforce firm policy at dispatch, before calls, and at completion. SQLite records the evidence and state needed to pick up the work later.

## Policy and agent judgment

The product boundary is the consequence of getting a rule wrong. Sending a letter to a prohibited destination or closing a task against a firm’s instructions warrants a code check. Deciding who needs an update, when to ask a clarifying question, and how to phrase an escalation depends on the case and the conversation. The agent uses the firm’s guidance and the case team for those decisions. The same tool surface serves every firm, and many communication changes can be made in firm memory without adding a firm-specific code path.

| Decision | Source | How it is applied |
| --- | --- | --- |
| Approver eligibility, channel restrictions, call and voicemail spacing, completion permission | [Firm policy JSON](../policies/) | The tools validate the current settings and check them before acting. |
| Recipient, mention type, case note versus task comment, when to update | Firm memory, case team, thread, and [notification skill](../skills/notifying-firm-staff/SKILL.md) | The model chooses and writes the update. The [notification audit](v3_realtime_replay.md#notification-audit) scores observed behavior. |
| Destination research, request scope, drafting, and follow-up strategy | Linked contacts, documents, history, firm guidance, and [runtime skills](../skills/) | The model evaluates evidence and proposes actions. Send and call tools verify route eligibility independently. |
| Learned preferences | Staff feedback and the [memory curator](#learning-from-staff-feedback) | A preference can guide future work. Enforced settings remain in human-managed policy. |

This approach is designed for measurable communication quality. For example, the model routed all 21 Okafor notifications in the three saved replays to the expected paralegal, while mention style varied across runs. A firm that needs a guaranteed communication behavior can promote that specific rule into shared validation.

## Runtime and data flow

```mermaid
flowchart LR
    Events["Assignment, comment, receipt, wake-up"] --> Router["Durable event router"]
    Router --> Agent["Checkpointed agent per task"]
    CMS["Case data, thread, documents, outreach"] --> Agent
    Memory["Firm memory, case and provider notes, skills"] --> Agent
    Agent --> Tools["Read, draft, approve, send, call, notify, schedule"]
    Policy["Validated firm policy"] --> Tools
    Tools --> Stubs["Simulated fax, email, calls, and CMS"]
    Router --> SQLite["SQLite ledger, checkpoints, and memory store"]
    Tools --> SQLite
    SQLite --> Viewer["CLI reports and trace viewer"]
```

- **Context.** The router keys a LangGraph thread by `<firmId>:<taskId>`. An assignment starts with the task, project, team, documents, inbound receipts, and relevant outreach. Subsequent runs add the new event and can look up current data. The tool context carries the firm, project, task, thread, and event IDs.
- **Events.** The router serializes each thread with a file lock shared across CLI processes. A comment or receipt can interrupt local work at a graph step. Send, call, and completion checks reject stale actions when a newer comment or receipt is queued. Successful runs acknowledge their events. Failed batches remain available through `drain --retry-failed`.
- **Time and receipts.** `tick` advances the persisted simulation clock and atomically queues due wake-ups. The agent schedules provider follow-ups and can cancel them when work changes. An `inbound` command supplies the task, contact, and external receipt ID, so repeated receipt delivery is deduplicated. It can also file a document. Initial inbox matching and the choice of when all requested materials have arrived are outside the current receipt checks.
- **Case data.** The original fixtures are in `data/*.json`. Scenario overlays add fields or records by ID. The read tools expose contacts, linked case documents, threads, and outreach. For example, the seeded Ortiz authorization leaves the DOB blank, and a simulated call to Midtown reveals the records vendor. The send tool accepts known channels on a linked contact or a supported vendor route backed by a staff message or answered call. A last failed attempt disqualifies a route.

[Router](../src/records_agent/router.py) · [CMS](../src/records_agent/cms.py) · [Tools](../src/records_agent/tools.py)

## Updating firm policy

The firm’s process owner, typically a managing attorney or operations lead, approves the policy and firm guidance. A maintainer reviews the change, updates the policy or memory, and validates it against representative cases before rollout.

- **Execution settings.** Edit `policies/<firmId>.json`. The schema validates the approval rule, completion permission, fax-only contact IDs, and call and voicemail spacing. Missing or invalid policy blocks the checked actions. The tools reload policy at action time. Changes to approval or fax-only settings change the payload fingerprint, so pending letters need a fresh matching approval. Changes to spacing apply at the next call.
- **Communication preferences.** Use `uv run python -m records_agent memory show <firmId>` to inspect memory and `memory add <firmId> "<preference>"` to append guidance in the database the firm uses. Existing firms’ memory is seeded once. Edit the stored guidance explicitly when changing a preference that is already there. In-flight threads see the update via the [memory diff](#keeping-memory-current).
- **New hard rules.** Define the rule, its scope, and what happens to in-flight work. Add the schema and action check, test allowed and blocked behavior, and replay the affected firms. The [onboarding skill](../.claude/skills/firm-requirements/SKILL.md) includes the rollout and compatibility workflow.

### Approval rules

A firm can choose `none`, `assigning_paralegal`, or a structured rule. The structured form selects a pool from the task author, case team, firm staff, or named users. It can filter by staff role and require a distinct approver count. For example, edit the `approval` value to `{"approvers": "case_team", "roles": ["Attorney"], "count": 1}` to require a case-team attorney. The gate rechecks who is eligible at send time.

### Drafts, receipts, and dispatch

1. **Backfill history.** The thread synchronizer reads historical comments in order and caches interpretations. A legacy “draft v1” comment can create a placeholder and an inferred approval record. A placeholder has no sendable letter or route. Prior outreach is loaded from `data/activity.json`.
2. **Present the draft.** Drafts are immutable and versioned per task and recipient. The approval request records who was asked, the IDs of the drafts, the attachment list, and each delivery route. The fingerprint covers letter content, recipient, route, approval and fax-only settings, and attachment IDs and names. For documents with content stored in the ledger, it includes that content too. Fixture references and externally stored documents do not currently have a byte-level fingerprint.
3. **Read replies.** `send request #N` binds to the presentation and its route. `send draft #N` refers to that draft’s latest presentation. The deterministic parser handles those commands and short approvals. A separate reply classifier interprets free-text replies, including partial approvals, holds, and revisions. The first request can accept a short approval or a classifier result marked certain when the rest of the checks pass. Later requests require an explicit command for dispatch. A hold or revision can invalidate a prior approval.
4. **Check and reserve.** Dispatch rejects unverified destinations and prohibited routes. Where approval is required, it also checks that the draft is current and has matching approval. It commits a send reservation before calling the external stub and records the result and outreach together. Retries recognize a previously sent draft. An uncertain reservation blocks another send until the outcome can be reconciled. Calls check the linked number, office hours, and recent attempts. Calls have no separate reservation.
5. **Continue where the thread left off.** Follow-up can use acknowledgment, partial-record, and complete-record events. The agent decides what’s still outstanding and whether to report, schedule, or complete. The completion tool enforces the firm’s permission and the task context. It leaves the assessment of document completeness to the agent.

[Policy checks](../src/records_agent/policy.py) · [Reply interpretation](../src/records_agent/thread_sync.py) · [Dispatch](../src/records_agent/outbound.py)

## Memory, skills, and delegation

Deep Agents uses a composite filesystem backend. Scratch files stay in thread state, reusable playbooks live under `/skills/`, and persistent files under `/memories/` use the SQLite store.

| Scope | Purpose |
| --- | --- |
| Task thread | Conversations and tool results survive between events. For critical state, the tools read the ledger directly. |
| Firm | The agent sees human-maintained instructions and learned preferences at every model call. The system prompt also includes the resolved execution settings. |
| Case | Related tasks can reuse case-specific observations, such as what has been requested. |
| Provider | Tasks can reuse operational facts such as confirmed routes, office hours, and release vendors. Provider notes share a namespace in the prototype. |

The six runtime skills cover [destination research](../skills/finding-the-destination/SKILL.md), [medical records drafting](../skills/records-request-drafting/SKILL.md), [letters of representation](../skills/letter-of-representation/SKILL.md), [reading task threads](../skills/reading-task-threads/SKILL.md), [notifications](../skills/notifying-firm-staff/SKILL.md), and [follow-ups](../skills/following-up/SKILL.md). The router reloads skill metadata at event boundaries. The separate [maintainer skill](../.claude/skills/firm-requirements/SKILL.md) is for people and coding agents working on the repository.

### Learning from staff feedback

The main agent proposes a preference and cites its evidence through `propose_firm_memory_update`. A separate structured-output model call scores the proposal from 1 to 5 based on the source, authority, evidence, generality, and conflicts with the firm’s instructions. An `apply` result needs at least 3 and appends the preference to firm memory. A case-specific result can go to the case file, or the curator can reject it. The ledger records the evidence, score, decision, rationale, and applied text.

The agent’s generic file tools have read access to firm memory and the skills directory. Direct writes to those paths are denied. Humans edit the firm instructions. The curator is the model-driven path for appending preferences. Its authority and evidence checks are model judgments over the supplied context, while the hard policy remains outside its write path.

### Keeping memory current

`FreshMemoryMiddleware` reloads the current firm guidance and resolved execution settings before each model call. When they differ from the previous snapshot in a thread, it appends a unified diff as a `[Notice]` in the conversation. This gives a task already in progress the updated instructions and an explanation of what changed. The trace viewer surfaces the diff as a timeline entry.

### Delegation and context size

The general-purpose subagent can research case information. A destination researcher also has the checked call tool. A drafter can save drafts. The main agent owns approval requests and dispatch, and the memory curator runs through its own tool call. The three delegated roles are available in the graph. The exported runs show the main agent using the tools directly.

Deep Agents provides a summarization path for growing threads. The saved runs did not reach it. The ledger keeps approvals, receipts, and pending work independently of thread length. The approval workflow uses durable CMS comments and ledger state so a task can handle other events while staff take time to reply.

[Agent assembly](../src/records_agent/agent.py) · [Memory middleware](../src/records_agent/memory.py) · [Curator](../src/records_agent/curator.py)

## Onboarding a new firm

1. Record the firm’s staff, case roles, timezone, and guidance. Include staff relationships such as the paralegal who supports an attorney where the firm uses them.
2. Ask the process owner to confirm which requirements need enforcement. Write the validated policy and seed firm memory with operational guidance. Give new firms scenario records and use an isolated database for the pilot.
3. Pilot ordinary tasks and cases with missing data, incorrect routes, ineligible approvers, and changed instructions. Test the existing firms alongside the new one. Use the viewer to audit judgment calls and ask the process owner to sign off before rollout.

[Castillo & Brandt](onboarding_castillo_brandt.md) is a worked onboarding exercise for three additional hard requirements. Its source changes were reverted after the pilot. The [static export](../results_viewer/castillo_brandt_pilot/index.html) retains the test run and the [Harlow pilot](../results_viewer/harlow_pike_tricky_pilot/index.html) shows an existing firm exercised on that extension.

## Verification

Model traces record the prompt, input messages, output, token counts, and timing. Tool logs capture arguments and results. The world log captures the actions that actually reached the simulator. The viewer brings them together with drafts, approvals, thread signals, and scheduled work. Its static export lets reviewers inspect a recorded run with the original case context bundled alongside it.

- **Offline tests.** The committed simulation baseline passed 89 tests with the live classifier case deselected. The worktree used for v3 adds a required runtime parameter to `post_comment`. With those changes included, 88 tests passed, one failed, and one was deselected. The scripted inbound test still calls the old signature. The suite covers wrong approvers, holds, partial and older approvals, changed routes, attachment references, fax-only and completion rules, office hours, call spacing, retries, and event recovery.
- **Model-driven v3 replay.** The [final run](../results_viewer/v3_realtime_replay/index.html) records every model call, tool result, and simulated action for the six assignments. The [replay report](v3_realtime_replay.md) describes coverage, pending work, and the manual notification audit. Each export includes the task state and traces needed to inspect it locally.
- **Live reply classifications.** `uv run pytest --live tests/test_reply_classifier_live.py` runs a paid model evaluation on labelled approval replies. It checks false approvals and missed approvals on that set.
- **Memory smoke check.** An offline run with scripted model outputs exercised a human memory edit and a curator-applied preference on the same checkpointed thread. Both appeared as diffs in the trace viewer. The exported v3 run contains no curator proposals or memory changes.

[Execution tests](../tests/test_execution_safety.py) · [Thread tests](../tests/test_thread_records.py) · [Viewer exports](../results_viewer/README.md)

## Prototype boundaries

- The assignment runs with local stubs and fictional case data. In the v3 worktree, saved drafts also appear as case documents. The optional Filevine adapter is scoped to a test project. It imports tasks, comments, case data, and document metadata into the CMS shape, can extract document text, and can write comments, case notes, and draft documents. It uses a separate local database by default and an allowlist for live staff mentions. The provided v3 replay uses local simulation for all actions. External outreach transport and actual delivery confirmation are separate integration work.
- The code checks call cadence and business hours. It leaves the text of a call or voicemail to the agent, and it has no holiday calendar in the current three-firm schema. V3 exposed the call-content gap in Harlow and a holiday fax at Delgado. The fixture data also lacks firm return details for some requests.
- The trace archive contains the full fictional case and model context. Production use would need tenant-scoped reads and writes, access controls and retention for traces, and a provider memory store limited to operational facts.
