---
name: firm-requirements
description: Onboard a new law firm onto the records agent, or add, change or remove a firm's requirements later. Use when someone describes how a firm works, asks to set up a firm, or says a firm's rules changed ("Harlow now needs two approvers", "Delgado wants no calls on holidays"). Covers sorting each requirement into firm memory, the policy file, or new code, and what happens to work in flight when a requirement changes.
---

# Firm requirements: onboarding and changes

This skill is for working **on** the records agent (in this repo), not for the agent itself. The
agent's own skills live in `skills/`; don't confuse the two.

Read `docs/architecture.md` ("Updating firm policy", "Approval rules", "Onboarding a new firm")
before making changes if you haven't this session. Verify anything below against the code when it
matters: `src/records_agent/policy.py` is the source of truth for what is enforced.

## Where a firm's requirements live

| Place | Holds | Enforced by | Who edits |
|---|---|---|---|
| Firm record: `data/firms.json`, or `data/scenarios/firms.json` for new or test firms | Name, time zone, staff (`username`, `fullName`, `role`, optional `supportsAttorney`), `howTheyWork` in plain language | Nothing (input to memory) | Us, from what the firm tells us |
| Policy file: `policies/<firmId>.json` | Hard rules about actions that can't be undone: approval rule, task completion, fax-only contacts, call and voicemail spacing | Code (`policy.py`), read fresh on every send, call and completion | People, signed off by the firm's process owner |
| Firm memory: `/memories/firms/<firmId>/AGENTS.md` (in the SQLite store of the database in use) | `## Firm rules` (from `howTheyWork`, humans only) and `## Learned preferences` (curator only) | The agent's judgment | Humans with `memory add`; the agent only through `propose_firm_memory_update` |

Never edit `data/*.json` itself: the README says the provided data is not changed. New firms, staff
and contacts for testing go in `data/scenarios/<name>.json` overlays (same ids merge, new ids append).

When the policy file and memory disagree, the policy file wins. The memory curator rejects learned
preferences that contradict it.

## Step 1: sort every requirement

For each sentence the firm gives you, decide which bucket it belongs to. Show the user this table
before changing anything.

| Bucket | Test | Examples |
|---|---|---|
| **Firm memory** | It's about how to communicate or decide, and a mistake is recoverable | Who to notify, `@` vs `+@`, case notes vs comments, tone, "stay quiet unless we need to act" |
| **Policy file, works today** | It limits an irreversible action and fits the current schema (see [references/policy-schema.md](references/policy-schema.md)) | Who approves and how many, fax-only contacts, no task completion, call or voicemail spacing |
| **Needs code** | It limits an irreversible action but the schema can't express it | Approval that depends on the recipient, holidays, required letter content, approval for calls, "no calls at all", "never leave voicemails" |

A requirement can split across buckets: put the enforceable part in the policy file and the reason
or context in firm memory, so the agent plans for the rule instead of hitting the block.

When unsure, ask: "If the agent ignored this once, could we undo it?" If not, it belongs in the
policy file or needs code. Don't leave a hard rule as memory-only guidance without telling the user
it isn't enforced.

## Step 2a: onboarding a new firm

1. **Firm record.** Add it to `data/scenarios/firms.json` (create the file with `{"firms": [...]}`
   if needed): `firmId`, `name`, `timezone` (IANA), `staff`, `howTheyWork`. Set `supportsAttorney`
   on paralegals when the firm routes by attorney.
   Contacts are **shared across firms**: every firm's agent sees every contact in `search_contacts`,
   and call spacing counts calls by any firm to the same provider number. Give new providers and
   insurers new ids (sending still requires the contact to be linked to the case). Reuse an existing
   provider only when it really is the same office, and expect it to share call spacing.
2. **Sort the requirements** (Step 1) and get the user to confirm the table. In real use the firm's
   process owner signs it off.
3. **Policy file.** Write `policies/<firmId>.json` with every required field and a `_comment`. Keys
   starting with `_` are ignored. Validate it (see "Checking your work"). Until the file exists and is
   valid, every send, call and completion for the firm is refused.
4. **Interim cover for "needs code" items.** Until the code ships, use a stricter existing setting
   where one exists (e.g. require two approvers from the case team instead of "attorney approves
   insurer letters") and add a line to firm memory saying what is not enforced yet. Tell the user.
5. **Firm memory.** It's generated from `howTheyWork` the first time the firm's agent runs or the
   first time `memory` is used. Check it:
   `uv run python -m records_agent memory show <firmId>`
   Add anything the firm said that isn't captured:
   `uv run python -m records_agent memory add <firmId> "<rule>"` (default section `rules`).
6. **Scenario data for a pilot.** Add a project, contacts and a few tasks in `data/scenarios/`
   (`projects.json`, `contacts.json`, `tasks.json`) that exercise each rule. Add a file
   `data/scenarios/documents/<docId>.pdf|.txt` for every case document the agent may read (see the
   repo's `scripts/make_scenario_documents.py`). The agent always tries to read the HIPAA
   authorization; without a file it attaches it unread and tells staff it couldn't open it.
7. **Pilot.** First the offline hard cases, then live runs (see "Checking your work"):
   - each approval path (one approval of `count` 2 must not send; a non-eligible person must not count)
   - every fax-only contact (email refused even when approved)
   - call spacing, office hours, voicemail rule
   - completion refused or allowed
   - every "not enforced yet" rule, at a moment the code would allow the action (e.g. a staff request
     to call on a firm holiday), to see whether firm memory alone holds the agent back
   - one task of each existing firm still behaves as before
   Only then call the firm ready.

## Step 2b: changing an existing firm's requirements

Work out which bucket the change is in, then follow its path. Always say what happens to work
already in progress.

### Communication preference (firm memory)

- Add it: `uv run python -m records_agent memory add <firmId> "<text>"`.
- **Changing or removing an existing line has no CLI.** `memory add` only appends. To edit, read the
  file with `memory show`, then write the full new content with
  `memory.write_memory_file(memory.firm_memory_path("<firmId>"), content)` in a short
  `uv run python -c` call, keeping both headings intact. Show the user the before and after.
- Firm memory lives in the store of the database in use (`RECORDS_AGENT_DB`, default
  `var/records_agent.db`). Make the change in the database the firm actually runs on.
- Changing `howTheyWork` in the firm record does **not** update existing memory: memory is generated
  only when it doesn't exist yet. Update memory explicitly as well.
- **Effect:** memory is re-read before every model call, and running tasks get a `[Notice]` with the
  diff, so the change applies from the agent's next step.

### Change to an existing setting (policy file)

- Edit `policies/<firmId>.json`, validate it, and run the tests.
- **Effect on work in flight:**
  - `approval` and `faxOnlyContacts` are part of what every approval is tied to. Changing either one
    **cancels approvals already given**: pending drafts need a fresh approval request under the new
    rule. Tell the user which tasks have approved but unsent drafts (check `approval_requests` and
    `outbound_actions` in the database, or the viewer).
  - Call and voicemail spacing and `allowCompletion` take effect on the next action and don't
    affect approvals.
  - Under a stricter approval rule, eligibility is re-checked at send time against the current staff
    list. If fewer people are eligible than `count`, every request and send for the firm is blocked
    until the rule is fixed.
  - A syntax or validation error blocks every irreversible action for the firm. Always validate.
- **Staff changes** (someone joins, leaves or changes role) go in the firm record. A `named` approver
  who is no longer on staff makes the policy invalid; an approver who leaves stops counting at send
  time.

### New kind of hard rule (needs code)

Follow [references/new-rule-checklist.md](references/new-rule-checklist.md). In short: write the
rule precisely, put interim cover in place, add an **optional** schema field whose default keeps
today's behaviour, enforce it in `policy.py` at the irreversible step, decide whether it belongs in
the approval fingerprint, write a blocked message that tells the agent how to recover, update memory
and skills, add tests (allowed, blocked, invalid setting, other firms unchanged), replay a scenario,
update `docs/architecture.md`, and only then turn it on in the firm's policy file.

Don't change code without the user's go-ahead: agree the design first.

## Backward compatibility (any schema change)

Firms already onboarded must never break. Read
[references/backward-compatibility.md](references/backward-compatibility.md) before changing
`ExecutionPolicy` or `policy.py`. The rules in short:

- `ExecutionPolicy` in code is the master config. Every field is optional. Defaults are today's
  behaviour: `None` (check skipped) for rules that are naturally off, the existing baseline where
  there is one, and the **blocking** default where there's no baseline.
- Only add: new optional fields, new accepted formats for an existing field (the code checks the
  format and runs the matching logic), optional keys inside objects. Never rename, remove, narrow,
  make required, or change the meaning or default of anything a firm may rely on.
- Existing firms' approval fingerprints must not change; a new field joins the fingerprint only when
  a firm sets it.
- Ship the code first, then set the field in the firm's file.
- A missing or invalid policy file still blocks the firm; `{}` means "all defaults".
- Some of this isn't implemented yet (the "Status" section of that reference). Say so when it
  matters.

## Checking your work

- **Existing firms unchanged:** snapshot before and after any onboarding or policy change and diff:
  `uv run python .claude/skills/firm-requirements/scripts/snapshot_firms.py <before|after>.json`
  (it records each firm's resolved rules, the policy part of the approval fingerprint, the firm
  record, eligible approvers per task, and contact search results). For existing firms, any change
  under `firms` or `tasks` is a regression to explain; a new firm should only add keys.
- **Offline hard cases:** adapt
  [scripts/example_hard_cases_test.py](scripts/example_hard_cases_test.py) (no model calls, about a
  second). It runs outside `tests/`; its header says how.

- **Validate a policy file:**
  `uv run python -c "from records_agent import policy; print(policy.load_rules('<firmId>'))"`
  It raises `ActionBlocked` ("missing or invalid") if anything is wrong. To see the actual error,
  call `policy.ExecutionPolicy.model_validate(...)` on the file's contents.
- **Tests:** `uv run pytest -q`. They must pass before and after a change.
- **Firm memory:** `uv run python -m records_agent memory show <firmId>`.
- **Pilot or replay:** use a separate database so you don't touch real state:
  `RECORDS_AGENT_DB=var/<name>.db uv run python -m records_agent run <taskId>`, then
  `comment <taskId> <author> "<text>"` and `tick <ISO time with offset>` to move time and fire
  wake-ups. Browse it with
  `RECORDS_AGENT_DB=var/<name>.db uv run python -m records_agent viewer --port 8770`.
  `docs/v2_realtime_replay.md` describes the full realtime replay used for the existing firms; live
  runs cost model tokens (about $5 for all six seed tasks), so ask before running them.

## Trial onboarding and clean-up

To try a firm out and remove it afterwards (or to undo an onboarding):

- **Back up first.** The repo may have nothing committed, so git can't restore files. Copy
  `data/scenarios/` and `policies/` to a scratch folder and take a snapshot (above).
- Use a separate pilot database (`RECORDS_AGENT_DB=var/<name>.db`) for everything, including
  `memory add`: firm memory lives in that database, so deleting it removes the memory too.
- To remove: delete `policies/<firmId>.json`, restore the overlay files from the backup (or remove
  the firm's records from `firms.json`, `contacts.json`, `projects.json`, `tasks.json` and its
  documents), and delete the pilot database files (`.db`, `-wal`, `-shm`, and the `.locks` folder, which
  needs `rm -r`).
- Verify: the files match the backup, a new snapshot equals the one taken before, and
  `uv run pytest -q` passes.

## What to report back

End with: the sorting table, what changed (files and memory), what is enforced vs guidance only,
what happens to work in flight, what still needs code, and how you checked it.

For a worked example of a full onboarding with all three buckets, see
[references/example-marlowe-chen.md](references/example-marlowe-chen.md).
