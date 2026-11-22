# Policy file schema (`policies/<firmId>.json`)

Defined by `ExecutionPolicy` and `ApprovalRule` in `src/records_agent/policy.py`. Validation is
strict: unknown keys, wrong types and invalid values make the whole file invalid, which blocks
every send, call and completion for that firm. Keys starting with `_` (e.g. `_comment`) are
dropped before validation.

"Required" below is the code **today**. The agreed design makes every field optional with
blocking defaults (`approval` → task author approves, `allowCompletion` → `false`,
`faxOnlyContacts` → `[]`); see [backward-compatibility.md](backward-compatibility.md). Until that
ships, write all three in every policy file.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `approval` | `"none"`, `"assigning_paralegal"`, or an approval rule object | yes | Who must approve a draft before it's sent |
| `allowCompletion` | bool | yes | Whether `complete_task` may close tasks |
| `faxOnlyContacts` | list of contact ids | yes (may be `[]`) | Contacts that must never be emailed. Each id must exist |
| `minCallSpacingHours` | int ≥ 0 | no (default 1) | Minimum hours between calls to the same provider |
| `minVoicemailSpacingHours` | int ≥ 0 | no (default 0) | Minimum hours between voicemails to the same provider |

## Approval rule object

```json
{"approvers": "case_team", "roles": ["Paralegal", "Attorney"], "count": 2}
{"approvers": "named", "users": ["jreyes", "dpike"], "count": 1}
```

| Field | Values | Meaning |
|---|---|---|
| `approvers` | `task_author`, `case_team`, `firm_staff`, `named` | The person who assigned the task, the case's team, anyone at the firm, or only `users` |
| `users` | staff usernames | Required with `named`, not allowed otherwise; each must be on the firm's staff; no duplicates |
| `roles` | staff roles; empty = any | Only people with these roles are eligible |
| `count` | int ≥ 1 (default 1) | How many different eligible people must each approve the same request |

`"assigning_paralegal"` is shorthand for `{"approvers": "task_author", "roles": ["Paralegal"]}` and
stays a string so approvals given under it keep matching.

## What each field is tied to

- **Approval fingerprint:** `approval` and `faxOnlyContacts`. Changing either one cancels approvals
  already given.
- **Checked at send time:** approval (with current staff and roles), destination verification,
  fax-only contacts, at-most-once sends.
- **Checked when asking for approval:** `request_approval` refuses to ask anyone who can't approve
  under the rule (e.g. an attorney who isn't on the case team), and refuses a route that the send
  would refuse (e.g. email to a fax-only contact).
- **Checked at call time:** the number is a provider on the case, office hours (the contact's
  `officeHours` or 9–17 on weekdays in the firm's time zone; no holidays), call and voicemail
  spacing. Calls are not covered by approval.
  - Spacing counts earlier calls to the provider's numbers by **any firm**, because outreach and
    contacts are shared.
  - `minVoicemailSpacingHours` only spaces voicemails: the **first voicemail is always allowed**,
    so a huge value means "at most one voicemail", not "no voicemails".
- **Checked on completion:** `allowCompletion`.
- **All irreversible actions:** refused while a newer comment or inbound event is waiting.

## Requirements this schema can't express today

These need code (see `new-rule-checklist.md`): approval that depends on the recipient or letter
type, approval for calls or voicemails, holiday or blackout dates, required letter content (return
line, letterhead), a send delay or cancel window after approval, "no voicemails" (a huge
`minVoicemailSpacingHours` still allows the first one), "no calls" (a huge `minCallSpacingHours`
still allows the first call), and channel rules beyond fax-only contacts.

Current firms, for reference:

```json
// policies/harlow-pike.json
{"approval": "assigning_paralegal", "allowCompletion": true, "faxOnlyContacts": []}
// policies/delgado.json
{"approval": "none", "allowCompletion": false, "faxOnlyContacts": ["i-300"]}
// policies/okafor.json
{"approval": "none", "allowCompletion": true, "faxOnlyContacts": [],
 "minCallSpacingHours": 48, "minVoicemailSpacingHours": 168}
```
