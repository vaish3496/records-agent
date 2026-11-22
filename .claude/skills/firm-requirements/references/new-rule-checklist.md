# Adding a new kind of hard rule

Use this when a firm's requirement limits an irreversible action (send, call, completion) and the
policy schema can't express it. Agree the design with the user before writing code.

## 1. Write the rule precisely

- Who it applies to, when, and the exceptions.
- What the agent should do instead when the rule blocks it.
- What happens to work in flight: approvals already given, drafts awaiting approval, wake-ups
  already scheduled.

## 2. Interim cover until it ships

- A stricter existing setting where one exists (e.g. a higher approval `count`, wider call spacing).
- A firm memory line describing the rule, marked as not enforced yet
  (`uv run python -m records_agent memory add <firmId> "..."`).
- Tell the user, and in real use the firm, that it's guidance only for now.

## 3. Design

| Part | Decide |
|---|---|
| Setting | Name and type of a new **optional** field on `ExecutionPolicy` (or a firm record field for data such as return details). Its default must keep today's behaviour so other firms don't change: `None` and skip the check, or the blocking default if there's no "off". If an existing field needs more expressive power, add a new **format** to it instead of changing the old one (see [backward-compatibility.md](backward-compatibility.md)) |
| Validation | Extra checks in `load_rules` (e.g. ids exist, dates parse, users are staff). Invalid → the whole policy is invalid |
| Enforcement point | The function in `policy.py` called at the irreversible step: `authorize_draft` / the send preflight in `outbound.send`, `call_target` for calls, the completion check, and `request_approval` in `tools.py` if asking for approval should already be refused |
| Fingerprint | Add the field to the approval fingerprint (`approved_payload`, currently `approval` and `faxOnlyContacts`) only if changing it should cancel approvals already given, and only when a firm sets it, so existing firms' fingerprints stay identical |
| Compatibility | Check the change against the allowed / not-allowed table in [backward-compatibility.md](backward-compatibility.md). Rollout: code first, firm file after |
| Blocked message | An `ActionBlocked` message that says what's wrong and how to recover ("Today is a firm holiday (11/26). Schedule the follow-up for the next business day.") |
| Agent guidance | Firm memory text, and a line in the relevant skill under `skills/` (e.g. `following-up`, `records-request-drafting`), so the agent plans for the rule instead of hitting the block |

## 4. Build and test

- Keep the change small and in the style of `policy.py`.
- Tests in `tests/test_execution_safety.py`, using the existing helpers:
  - allowed when the rule is satisfied
  - blocked when it isn't, with the expected message
  - an invalid setting makes the policy invalid
  - the default leaves current firms unchanged
  - fingerprint behaviour if the field affects approvals
  - the compatibility tests in [backward-compatibility.md](backward-compatibility.md): every
    existing firm's decisions and fingerprint unchanged, `{}` gives the defaults, every old format
    of a changed field still accepted
- `uv run pytest -q` must pass.

## 5. Scenario and replay

- Add a scenario task in `data/scenarios/` that exercises the rule.
- Run it on a separate database (`RECORDS_AGENT_DB=var/<name>.db`) and check the agent's behaviour in
  the viewer.
- Before shipping, ask whether to run a full realtime replay of all firms to catch regressions
  (see `docs/v2_realtime_replay.md`; about $5).

## 6. Document and turn on

- `docs/architecture.md`: the schema table, "What the code enforces", "Not enforced", and the
  onboarding "configurable without code" list.
- `references/policy-schema.md` in this skill.
- Then set the field in the firm's policy file, validate it, and remove the "not enforced yet" memory
  line.

## Worked designs (from the planning discussion; not implemented)

- **Approval by recipient:**
  `"approval": {"default": <rule>, "byRelationship": {"Insurance Carrier": <rule>}}`, keyed on
  `project.contacts[].relationship`. `approval_rule(settings)` becomes
  `approval_rule(settings, contact_id)`. It's part of the fingerprint already. This is a third
  **format** of `approval`: the string and the plain rule object must keep working unchanged, and
  their fingerprints must not change.
- **Holiday blackout:** `"blackoutDates": ["2026-11-26", ...]` in the firm's time zone, enforced in
  `call_target`, `outbound.send` and `request_approval`. Not part of the fingerprint.
- **Required return line:** `returnDetails` on the firm record plus `"requireReturnDetails": true`.
  At send time, the draft body must contain the exact line. Content is already hashed, so no
  fingerprint change.
- **No voicemails:** `"allowVoicemail": false`, refused in `call_target` when `leave_voicemail` is true.
