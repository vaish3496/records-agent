# Records Request Agent: architecture (v0.3)

## Core idea

The checkpointed agent chooses how to research a destination, draft a request, ask for help, and follow up. Tools enforce firm policy only where an action can't be undone: sending a fax or email, calling a provider, and completing a task. Everything else (drafting, comments, case notes, who to notify) is the agent's judgment, guided by firm memory. The SQLite ledger records approvals, outbound reservations, and event delivery.

## Decisions so far

| Topic | Decision |
|---|---|
| Orchestration | `deepagents==0.7.41`, Sonnet 5.5 (via OpenRouter for now) |
| Workflow | The agent chooses its steps. Tools enforce preconditions only for irreversible effects (send, call, complete task). |
| Firm rules | Validated execution settings per firm (including a configurable approval rule), plus human-readable guidance and learned preferences in memory. |
| Wake-ups | For provider follow-ups only. An unanswered approval request waits for staff; the agent doesn't schedule a wake-up to chase it. |
| Case documents | Readable through `read_document` when their contents are available (documents added during a case, or seeded files in `data/scenarios/documents/`). |
| Memory | Per task (the thread), per case, per firm, per provider (shared across firms). One store namespace today; see "Deep Agents usage and known gaps". |
| Run model | One **checkpointed LangGraph thread per task**, resumed on every new event. We watch how it behaves as context grows. |
| Storage | SQLite: `SqliteSaver` checkpointer, `SqliteStore` memory store, and a ledger (drafts, approval requests and approvals, reply interpretations, outbound reservations, events, wake-ups, inbound receipts, action log, memory changes) |
| Firm memory changes | Only via `propose_firm_memory_update`, gated by a memory curator score |
| History before the agent | Read from the thread before every run: old "draft vN" comments become placeholder drafts and inferred approval requests; `activity.json` is seeded into the outreach history |

## Component diagram

```mermaid
flowchart TB
    subgraph Events["Events"]
        E1["New task assigned to casebot"]
        E2["New comment / mention on the task"]
        E3["Inbound: fax, email, records received"]
        E4["Wake-up the agent scheduled for itself"]
    end

    R["Event router<br/>event → thread_id = firm:taskId<br/>formats event as a message"]

    subgraph Agent["Deep agent (one checkpointed thread per task)"]
        A0["Main agent<br/>Sonnet 5.5 ·<br/>summarization when context grows"]
        SA1["subagents (defined, not yet used in runs):<br/>destination_researcher · drafter · read-only general-purpose"]
        A0 <--> SA1
    end

    subgraph Knowledge["What the agent knows"]
        M1["/memories/firms/&lt;firm&gt;/AGENTS.md<br/>how the firm works + learned preferences<br/>(always loaded)"]
        M2["/memories/providers/&lt;contactId&gt;.md<br/>learned provider facts, shared across firms"]
        M3["/memories/cases/&lt;projectId&gt;.md<br/>case notes across tasks"]
        SK["/skills/*<br/>how-to playbooks, loaded on demand"]
    end

    subgraph Tools["Tools"]
        T1["Read: get_task · get_project · read_document · get_contact ·<br/>search_contacts · get_outreach_history ·<br/>get_inbound_receipts · get_current_time"]
        T2["Outreach (checked): send_fax · send_email · place_call"]
        T3["CMS write: request_approval · post_comment ·<br/>post_case_note · complete_task (checked)"]
        T4["Agent: save_draft · list_drafts ·<br/>schedule_wakeup · list/cancel_wakeup"]
    end

    subgraph Infra["Infrastructure (SQLite)"]
        CP["Checkpointer<br/>(thread state)"]
        ST["Memory store<br/>(/memories files)"]
        LG["Ledger<br/>(drafts, approvals, outbound,<br/>events, receipts)"]
        AL["Action log<br/>(every tool call + result)"]
        SC["Wake-up scheduler"]
    end

    W["Outside world + CMS<br/>(stubs/world.py)"]

    Events --> R --> A0
    A0 --- Knowledge
    A0 --> Tools
    T2 --> W
    T3 --> W
    Tools --> AL
    Tools --> LG
    A0 --- CP
    Knowledge --- ST
    T4 --> SC --> E4
```

## A task's life over several days

```mermaid
sequenceDiagram
    autonumber
    participant Ev as Event
    participant R as Router
    participant Ag as Agent thread (firm:900101)
    participant Mem as Memories / skills
    participant W as World / CMS
    Ev->>R: task 900101 assigned (with existing thread)
    R->>Ag: message: task, thread, case snapshot
    Ag->>Mem: firm memory loaded, reads drafting skill
    Ag->>Ag: plan: v1 approval was overtaken by attorney's change → new draft
    Ag->>W: save_draft(v2) + request_approval(v2, jreyes, delivery route)
    Ag->>Mem: append case note: v2 awaiting jreyes approval
    Note over Ag: thread pauses (checkpointed)
    Ev->>R: comment from jreyes: "send request #35;N"
    R->>Ag: resume thread with message: new comment
    Ag->>W: send_fax(draft v2) to Lakeshore records fax
    Ag->>Ag: schedule_wakeup(+7 business days, "check for records")
```

## Event → agent thread

- `thread_id = "<firmId>:<taskNoteId>"`. The router builds or resumes that thread.
- **First event:** the message contains the task, its comment thread and a snapshot of the case (project, team, linked contacts, documents, related activity). Same scope as the `TaskContext` discussed earlier: only this case, not the whole firm.
- **Later events:** the message carries the new thing ("new comment from jreyes: send", "inbound fax from Granite", "wake-up you scheduled: check Sunset Chiro"). The agent re-reads current data with CMS read tools when it needs to, because contacts and threads may have changed since its last turn.
- `context_schema` carries `firm_id`, `project_id`, `task_id` and the event IDs for tools to use.

## Knowledge: memory and skills

All memory lives under `/memories/` on a deepagents `CompositeBackend` route to a `StoreBackend` (persisted in SQLite). The agent reads and edits it with the built-in file tools.

| Path | Scope | Contents | Loaded |
|---|---|---|---|
| `/memories/firms/<firm>/AGENTS.md` | per firm | `howTheyWork` written as instructions (approvals, who to notify, `@` vs `+@`, notes vs comments, never-do rules), plus preferences learned from staff feedback. The current `policies/<firm>.json` settings are appended when it is loaded | Always (re-read before every model call, so it is in the system prompt) |
| `/memories/providers/<contactId>.md` | per provider, **shared across firms** | Operational facts learned from outreach: "uses ClearPath ROI", "fax 0411 dead", "answers email faster than phone", hours | On demand |
| `/memories/cases/<projectId>.md` | per case | What has been requested from whom across all tasks on the case | On demand (the memory prompt names the location) |
| The task thread itself | per task | Full conversation and tool history | Via checkpointer |

### Updating firm memory (needs a very strong reason)

The firm file has two sections:

```markdown
## Firm rules            ← written by us from howTheyWork; the agent never edits this
## Learned preferences   ← the agent can add / change entries, only through the curator
```

- The main agent and its subagents **cannot write** `/memories/firms/**` directly (deepagents `FilesystemPermission(operations=["write"], paths=["/memories/firms/**"], mode="deny")`). Reading is allowed.
- To change it, the agent calls `propose_firm_memory_update(change, evidence)`, with evidence being the comment ids / events that justify it.
- The tool runs the **memory curator** (a separate LLM call with structured output, its own prompt, no other tools). It scores the proposal and either applies it or rejects it:

| Criterion | High score | Low score |
|---|---|---|
| Source | Explicit instruction from firm staff ("from now on, always fax Lakeshore") | Agent's own inference |
| Authority | Attorney / role that owns the process | Intake, or someone outside the case team |
| Generality | Applies to future tasks firm-wide | One-off for this task or case (→ case memory instead) |
| Evidence | Stated or repeated across tasks | Single ambiguous comment |
| Conflict | Consistent with Firm rules and enforced settings | Contradicts a Firm rule or `policies/<firm>.json` (→ always rejected) |

- Output: `{score: 1-5, decision: apply | reject | redirect_to_case_memory, rationale, final_text}`. Apply only at score ≥ 3. Changes are not announced to the firm.
- Every proposal, score and decision goes to a `memory_changes` table; applied changes keep their evidence so they can be reviewed or rolled back.
- The criteria above are the curator model's judgment over the evidence the agent supplies; nothing verifies the quoted comments or the speaker's role in code. It was exercised in development runs (a staff preference scored 4 and applied); the two saved evaluation databases contain no curator decisions.

### Keeping memory fresh in long-lived threads

deepagents loads memory and skills once per thread by default. Our threads live for weeks, so:
- `FreshMemoryMiddleware` re-reads memory **before every model call** (main agent and subagents). A change made by firm staff, or by the curator earlier in the same run, reaches the very next model call.
- When memory differs from what the thread last saw, a `[Notice]` message with the diff is added to the thread, because older turns and summaries may reflect the old version.
- The router resets `skills_metadata` on every event, so skill edits reach existing threads.

**Cross-firm sharing rule (intent, not yet enforced):** provider memory should hold only facts about the provider's operations (channels, vendors, hours, requirements), never patient names, case details or firm names. Today the memory prompt only says provider notes are shared with every firm; nothing checks what is written, and no eval covers it yet. Writing case or provider notes is the agent's choice and happens inconsistently (it recorded Midtown's vendor in one run and nothing in others).

**Skills** (`/skills/<name>/SKILL.md`, loaded when relevant):

| Skill | Covers |
|---|---|
| `records-request-drafting` | What a records/bills/imaging request letter contains, required identifiers (name, DOB, DOS range), attaching the signed authorization. Before sending: look for each required item in every available source (contacts, case documents, task thread, case notes, outreach) and, only if something is still missing, ask once, in one comment, the person the firm says handles the case |
| `letter-of-representation` | LOR + insurer requests (claim numbers, PIP logs) |
| `finding-the-destination` | Choosing among messy contact channels, using activity history, ROI vendors, calling to confirm |
| `following-up` | Cadence, business hours, voicemail etiquette, when to switch channel, when to escalate |
| `reading-task-threads` | Approvals, who can approve, change requests after approval, answers to the agent's questions |
| `notifying-firm-staff` | Act vs FYI, how to write a useful update, what to put in a case note vs a comment |

## Tools

Only the tools marked **checked** enforce firm policy (see "Updating firm policy"). The rest are thin wrappers that do what the agent asks.

| Group | Tools | Notes |
|---|---|---|
| Read | `get_task`, `get_project`, `read_document`, `get_contact`, `search_contacts`, `get_outreach_history`, `get_inbound_receipts`, `get_current_time` | Added read stubs (the provided stubs only write). `read_document` returns the text of a document on the current case: content stored for documents added during a case, or a seeded file in `data/scenarios/documents/<docId>.pdf\|.txt` |
| Drafts | `save_draft`, `list_drafts` | Drafts are immutable; attachment ids are validated against the case's documents |
| Approval | `request_approval` | Posts the request comment with the exact drafts and delivery routes, and records it. Where approval is required, only people the firm's approval rule makes eligible can be asked (at least as many as the rule requires), and every route must be a verified destination |
| Outreach (**checked**) | `send_fax`, `send_email`, `place_call` | Sends go by `draft_id`, at most once, to a verified destination; where approval is required, only the approved draft and route. Calls only to case providers, in office hours, within call/voicemail spacing |
| CMS write | `post_comment`, `post_case_note`, `complete_task` (**checked**) | Comments and notes post the agent's text as written, mentions included, and `post_comment` accepts any task id: notification rules are the agent's judgment. `complete_task` is refused where the firm forbids it |
| Scheduling | `schedule_wakeup`, `list_wakeups`, `cancel_wakeup` | `tick` moves the simulation clock and queues due wake-ups. Used for provider follow-ups; approval requests get none |
| Memory | `propose_firm_memory_update` | Goes through the memory curator; the only way to change firm memory |

Subagents are configured but none was invoked in any recorded run: `destination_researcher` (read tools and `place_call`), `drafter` (read tools and drafts), and a `general-purpose` override with no CMS-write or outreach tools. All of them inherit the deepagents file tools, so they can still write files outside the protected paths (`/memories/cases`, `/memories/providers`, scratch files); only `/memories/firms` and `/skills` are write-protected.

## Context growth (the experiment)

Long-running tasks (900302's follow-ups, Harlow approval rounds) will grow the thread. What we have:
- deepagents' built-in summarization middleware compacts old turns.
- Durable state (drafts, approvals, outreach, receipts, wake-ups) lives in the ledger and is re-read through tools, so it doesn't depend on old turns. Case and provider notes are written only when the agent chooses to.
- Large tool results (full contact lists, documents) can be offloaded to files by the filesystem middleware.

**Not demonstrated yet:** no recorded thread has been long enough to trigger summarization. The plan is to measure tokens per turn, turns until summarization, and whether the agent still gets facts right afterwards (e.g. that v1 was superseded). If it degrades, the fallback is a fresh run per event that rebuilds context from the ledger and memory.

## Observability and evals

- **Action log:** every tool call with arguments, result, thread and time. This is the source of truth for "what did the agent do".
- **Viewer** (`python -m records_agent viewer`): every run's model calls, tool calls and outside-world calls, drafts, approval requests and reply interpretations.
- **Offline regression tests** (`pytest`) cover the hard rules against SQLite and the local stubs: approval by the wrong person, changed or unapproved routes (including the same draft presented on two routes), holds, partial approval, approvals of older requests, approval rules (case team, any staff, named approvers, approver counts, approvers who leave, invalid or unsatisfiable rules), reading case documents, fax-only contacts, task completion, call spacing and hours, at-most-once sends under retries and crashes, event recovery.
- **Live reply-classifier set** (`pytest --live`): labelled replies; no approval may ever be invented.
- **Not built yet:** soft-rule evals (mention style and recipient per firm, case notes vs comments, staying quiet at Harlow) and judgment scoring (which Mercy location, ask vs act, channel choice). Evidence for these is currently the recorded runs, reviewed by hand.

## Updating firm policy

Firm rules live in two places, with a clear split:

| Where | What | Who changes it | Enforced by |
|---|---|---|---|
| `policies/<firm>.json` | Rules about **actions that can't be undone**: approval mode, fax-only contacts, whether tasks may be completed, call and voicemail spacing | People, in configuration | Code (`policy.py`), on every send, call and completion, read fresh each time |
| Firm memory (`/memories/firms/<firm>/AGENTS.md`) | Everything else: who to notify, `@` vs `+@`, task comment vs case note, tone, preferences | People (Firm rules section) and the curator (Learned preferences) | The agent's judgment |

Where both speak to the same thing, the policy file wins. The curator sees the enforced settings and rejects any learned preference that contradicts them.

What the code enforces, and nothing more:
- **Sends** (`send_fax`, `send_email`): when approval is required, the draft is the latest for its recipient and was approved by enough distinct eligible approvers (see [Approval rules](#approval-rules)), each of whom was asked in, and replied to, a request that presented this exact content, channel, destination and attachments, with no later hold or change (an approval authorizes only the route of the request it answers, and a staff hold after that request cancels it, even if the draft is presented again; a fresh explicit approval of a newer request can release it); the destination is verified on the contact (or a vendor confirmed by staff or an answered call) and its last attempt didn't fail; fax-only contacts are never emailed; each draft goes out at most once (reserved before dispatch, so a crash mid-send blocks retries instead of sending twice).
- **Calls**: the number belongs to a provider on the case, the office is open (the contact's `officeHours`, else 9–17 on weekdays in the firm's time zone; there is no holiday calendar), and the firm's call and voicemail spacing is respected (default 1 hour between calls). Calls don't go through approval, even where the firm requires it for letters.
- **Completing a task**: only where the firm allows it.
- **All of the above**: refused if a newer comment or inbound event is waiting, so a "hold on" can't be overtaken by an action already in flight.

Not enforced (agent judgment, firm memory): drafts, comments and case notes (including which task they go on), mentions and recipients, wake-ups, what a call or voicemail says (it can include patient details without approval), calling on public holidays, contacting a provider after its records were received, and whether a *different* letter to the same recipient duplicates earlier outreach.

The schema rejects unknown or invalid settings, and an invalid file blocks irreversible actions until fixed. Approval fingerprints include only `approval` and `faxOnlyContacts`, so changing them requires re-approval while tuning call spacing doesn't. A new kind of enforceable rule needs a schema field, a check and a test.

### Approval rules

`approval` is `"none"`, the shorthand `"assigning_paralegal"`, or a structured rule:

```json
"approval": {"approvers": "case_team", "roles": ["Paralegal", "Attorney"], "count": 2}
"approval": {"approvers": "named", "users": ["jreyes", "dpike"], "count": 1}
```

| Field | Values | Meaning |
|---|---|---|
| `approvers` | `task_author`, `case_team`, `firm_staff`, `named` | Who can approve: the person who assigned the task, the case's team, anyone at the firm, or only the people in `users` |
| `users` | firm staff usernames | Required with `named`, not allowed otherwise. A name that isn't on the firm's staff makes the policy invalid |
| `roles` | firm staff roles; empty = any | Only people with these roles (from the firm's staff list) are eligible |
| `count` | ≥ 1 (default 1) | How many different eligible people must each approve the same request |

`"assigning_paralegal"` means `{"approvers": "task_author", "roles": ["Paralegal"]}`. It stays a string so approvals already given under it keep matching. Eligibility is checked again at send time against the current staff list, so an approver who leaves the firm or changes role stops counting. Changing the rule changes the approval fingerprint, so approvals given before the change no longer count. If fewer people are eligible than `count`, every request and send is blocked until the policy is fixed.

## Test-scenario data

`data/` is the provided sample data and is not edited. `data/scenarios/<name>.json` adds fictional records for scenarios the sample doesn't cover: a record whose id matches a provided one adds fields to it (e.g. structured office hours for Sunset Chiropractic, from its contact note), any other record is appended (e.g. task 900103).

`data/scenarios/documents/<docId>.pdf|.txt` holds the contents of seeded case documents, which `data/projects.json` lists by name only. `scripts/make_scenario_documents.py` writes them. Today there is one: `d-3.pdf`, Samuel Ortiz's signed authorization, with the date of birth deliberately left blank so that task 900301 has to ask the firm for it.

## History that predates the agent

Before every run, the thread sync (`thread_sync.py`) reads the whole task thread. It is idempotent: each comment is interpreted once.

- **Drafts:** a casebot comment like "Draft request … attached as draft v1" that wasn't made with `request_approval` becomes an inferred approval request for a placeholder draft (`source=backfill`, no stored content, recipient unknown). With no content, it **can't be sent**; the agent has to write a new draft.
- **Approvals:** replies after that comment are interpreted like any other reply, so "send" from jreyes is recorded as an approval of the placeholder, and dpike's "change the date range" as a change request.
- **Outreach:** `activity.json` is seeded into the outreach history (`source=seed`) when the ledger is created, so call spacing and channel choices see contact made before the agent existed.

On a task's first run, the message to the agent lists what was found, e.g. "draft v1 (comment 1, content not available)".

## Drafts and approvals

**Drafts** are immutable; revising a letter saves a new draft. Versions count per (task, recipient), so staff see "Lakeshore Orthopedics v2" and "Midtown Imaging Center v1", never a task-wide "v3" for a different letter. Each draft has a content hash. Drafts from threads that predate the agent (recipient unknown) count towards every recipient's numbering, so the agent's revision of an old "draft v1" becomes v2.

**Approval requests** present each draft, attachment list, and delivery route to the approver. The ledger binds the request to the draft hash and a fingerprint of the outbound payload, documents, destination, and the approval-relevant policy settings (`approval`, `faxOnlyContacts`). A firm that requires approvals can only send a current draft with approval from enough eligible approvers (per the firm's approval rule) and no intervening hold or revision request. Later approval requests require a request or draft ID in the reply, since a bare “send” may refer to an older notification. Historical approvals without a bound route remain useful for inspection.

**Replies** are read against every draft still awaiting approval, not only the latest request (`thread_sync.py`, before every run, one cached interpretation per comment). A draft is awaiting approval if any request so far listed it, it hasn't been sent, and it is the newest version for its recipient. This covers new asks in the same thread: the agent posts a second request, and the approver can still answer the first.
- `send request #N` / `send draft #N` approves exactly that request's or draft's pending drafts, whichever request it was. `send request #N` is recorded against #N itself, so it authorizes #N's route only, even if the same draft was later presented on another route.
- A bare approval ("send", "approved") is *recorded* against the latest request's drafts only, since it doesn't say which. After a task's first request it doesn't *authorize* a send: the send check requires an explicit `send request #N` / `send draft #N` for any later request.
- Anything else goes to the reply classifier, which sees every pending draft with its id and request and decides per draft. A plain approval covers only the latest request; an earlier draft is approved only if the reply clearly refers to it.

Fax and email dispatch reserve the action in SQLite before calling the simulated world. The send and its outreach record are then committed together. A completed action can return its prior result on retry. A reservation without a confirmed result blocks automatic resends until its outcome can be checked. Calls have no reservation: the call and its outreach record are committed in one transaction, so a crash between them could lose the record and allow a repeat call. Whether a *different* letter to the same recipient duplicates earlier outreach (for example from an overlapping task) is the agent's judgment; it sees the case's outreach history.

## Event recovery and local simulation

The router serializes work for each task using a file lock shared by CLI processes. It acknowledges events after a successful run. Failed batches stay in the ledger and can be retried with `drain --retry-failed`. A new comment or inbound event can interrupt a local worker. Write tools also check for newer events before applying an action, including events submitted from another process.

`tick` advances the persisted simulation clock, atomically turns due wake-ups into queued events, and processes the queue. The local Midtown call fixture can answer with its ROI vendor. `inbound` accepts a simulated acknowledgment, partial receipt, or complete receipt explicitly matched to a task and contact. Receipts are recorded and delivered to the agent as events, and attached to the case as a document only when the receipt includes one (`--document`); whether to keep contacting a provider afterwards is the agent's judgment (no check blocks it).

The world still simulates calls and sends. Seeded documents are references unless a scenario file supplies their contents (see [Test-scenario data](#test-scenario-data)). A live adapter would need authorized file contents, delivery status, response routing details, and a way to reconcile uncertain sends with the provider.

## Onboarding a new firm

1. **Firm record:** name, time zone, staff with roles (and `supportsAttorney` where relevant) and `howTheyWork` in plain language. In this repo that is `data/firms.json` or a `data/scenarios/firms.json` overlay; in production it comes from the firm's CMS.
2. **Enforced settings:** write `policies/<firmId>.json` (approval rule, task completion, fax-only contacts, call and voicemail spacing). It is validated strictly. Until it exists and is valid, every send, call and completion for that firm is refused.
3. **Firm memory:** generated from `howTheyWork` the first time the firm's agent runs. Review the "Firm rules" section (`python -m records_agent memory show <firmId>`) and add anything the firm said that isn't captured (`memory add`).
4. **Classify each rule:** irreversible-action rules that fit the policy schema go in the policy file; communication preferences go in firm memory. Who approves, and how many, fits the [approval rule](#approval-rules) (e.g. attorney approval is `{"approvers": "case_team", "roles": ["Attorney"]}`). A hard rule the schema can't express (e.g. conditional approval, approval for calls, "no calls at all") needs a schema field, a check in `policy.py` and a test before the firm goes live.
5. **Sign-off:** the firm's process owner (typically the managing attorney or operations lead) approves the policy file and the "Firm rules" section before go-live, and owns later changes to both. Learned preferences added by the curator stay reviewable in `memory_changes`.
6. **Pilot:** run a few representative tasks as scenarios (`data/scenarios/`), review them in the viewer, then go live.

What is configurable without code today: any communication preference (firm memory), and within the policy schema, the approval rule (none, the task author, the case team, any staff or named people, filtered by role, with a required count), completion on/off, fax-only contacts and call/voicemail spacing. Conditional approval, approval of calls, channel rules beyond fax-only contacts, holiday calendars, firm letterhead/return details and per-firm skills need code.

## Deep Agents usage and known gaps

Used from `deepagents==0.7.41`: checkpointed threads (`SqliteSaver`), a `CompositeBackend` (`/memories/` on `StoreBackend`, `/skills/` read-only on disk, everything else per-thread state), on-demand skills, filesystem write permissions protecting firm memory and skills, memory middleware (subclassed to reload before every model call), and summarization.

Not used, or not demonstrated:
- **Todo planning** is opt-in in 0.7.41 and isn't configured. The ledger holds the durable "what's outstanding"; a model-kept todo list could drift from it.
- **Subagents** are configured but were never invoked in recorded runs.
- **Summarization/compaction** hasn't been triggered by any recorded thread.
- **Human-in-the-loop (`interrupt_on`)** isn't used. Harlow's approvers answer in the CMS thread, often days later, and the thread must keep handling other events meanwhile, so approvals are modelled as approval requests in the ledger plus a code check at send time. `interrupt_on` fits a dedicated approval UI, confirming an unverified destination, or a supervised review mode for newly onboarded firms.
- **Behaviour gaps seen in end-to-end replays:** calls and voicemails aren't gated by approval, so a Harlow voicemail can carry patient details nobody approved; mention style (`@` vs `+@`) depends on the model following firm memory and slipped once; there's no holiday calendar, so the agent sometimes calls on Thanksgiving; letters have no firm callback number because none is on file.
- **Memory namespaces:** all firms share one store namespace. Writes to firm memory are blocked, but any firm's agent can *read* other firms' firm and case memory. A multi-tenant deployment should scope `/memories/firms` and `/memories/cases` per firm and keep only `/memories/providers` shared. The CMS read tools likewise accept any task or project id; in production they would be limited to the firm the run belongs to.
