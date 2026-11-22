# Worked example: onboarding Marlowe & Chen (fictional)

## What the firm told us

Time zone America/Chicago.

1. "Paralegals assign tasks to the agent."
2. "Requests to medical providers must be approved by the paralegal on the case."
3. "Anything going to an insurance company must be approved by the attorney on the case."
4. "Never email Lone Star Mutual. Fax only."
5. "Don't call any office more than once every 72 hours, and never leave voicemails."
6. "No outreach on our firm holidays: Thanksgiving, the day after, Christmas Eve and Christmas."
7. "Every letter must include our return line: Marlowe & Chen Records Desk, fax 512-555-0199,
   records@marlowechen.example."
8. "Post updates as case notes. Use @ only when we need to do something."
9. "Never mark tasks complete."

## Sorting table

| # | Requirement | Bucket | How |
|---|---|---|---|
| 1 | Paralegals assign tasks | Firm memory | Context |
| 2 | Case paralegal approves provider requests | Policy, works today | `{"approvers": "case_team", "roles": ["Paralegal"]}` |
| 3 | Case attorney approves insurer letters | Needs code | Approval by recipient |
| 4 | Fax only for Lone Star Mutual | Policy, works today | `faxOnlyContacts: ["<Lone Star contact id>"]` |
| 5a | One call every 72h | Policy, works today | `minCallSpacingHours: 72` |
| 5b | No voicemails | Needs code | `allowVoicemail: false`. Interim: firm memory, plus a huge `minVoicemailSpacingHours`, which only blocks repeat voicemails (the first one is allowed) |
| 6 | No outreach on firm holidays | Needs code | `blackoutDates` |
| 7 | Return line on every letter | Needs code | `returnDetails` + `requireReturnDetails` |
| 8 | Case notes, @ only for action | Firm memory | Communication style |
| 9 | Never complete tasks | Policy, works today | `allowCompletion: false` |

## Files

`data/scenarios/firms.json` (overlay; new firm appended):

```json
{"firms": [{
  "firmId": "marlowe-chen", "name": "Marlowe & Chen", "timezone": "America/Chicago",
  "staff": [
    {"username": "achen", "fullName": "Alice Chen", "role": "Attorney"},
    {"username": "bmarlowe", "fullName": "Ben Marlowe", "role": "Attorney"},
    {"username": "cortiz", "fullName": "Carla Ortiz", "role": "Paralegal", "supportsAttorney": "achen"}
  ],
  "howTheyWork": ["...the nine sentences above..."]
}]}
```

`policies/marlowe-chen.json` (what works today, with interim cover for rule 3):

```json
{
  "_comment": "Marlowe & Chen. Interim: insurer letters need attorney approval, which the schema can't express yet, so every draft needs a paralegal and an attorney on the case team.",
  "approval": {"approvers": "case_team", "roles": ["Paralegal", "Attorney"], "count": 2},
  "allowCompletion": false,
  "faxOnlyContacts": ["i-310"],
  "minCallSpacingHours": 72,
  "minVoicemailSpacingHours": 100000
}
```

Firm memory additions (after `memory show marlowe-chen`):

```
memory add marlowe-chen "Not enforced yet: no outreach on 11/26, 11/27, 12/24, 12/25. Don't call, fax or email on those days."
memory add marlowe-chen "Not enforced yet: every letter must end with the return line: Marlowe & Chen Records Desk, fax 512-555-0199, records@marlowechen.example."
memory add marlowe-chen "Approvals: provider requests need the case paralegal; insurer letters need the case attorney. Until that's enforced, every draft needs both."
memory add marlowe-chen "Not enforced yet: never leave voicemails, even if staff ask for one. Call without a voicemail."
```

`count: 2` means two different eligible people. With a case team of one paralegal and one attorney,
that is both of them. With two attorneys (or two paralegals) on the case team, those two can approve
without the other role; the trial confirmed this. Check each case team.
`i-310` stands for Lone Star Mutual's contact id: it has to exist in contacts (add it to
`data/scenarios/contacts.json`), or the policy file is invalid.

## Interim limitations to tell the firm

- Provider requests need two approvals instead of one until approval by recipient ships.
- Holidays and the return line are guidance only; the approver sees the return line in every draft.
- "No voicemails" is guidance only: the code allows the first voicemail to each office.
- A case team with two attorneys can approve a draft without the paralegal.

## Pilot tasks to add in `data/scenarios/tasks.json`

1. A provider records request (one paralegal approval, later one after the code ships).
2. An insurer letter of representation (needs the attorney).
3. A request to Lone Star Mutual (must be faxed).
4. A follow-up whose wake-up lands on 11/26 (must not call), and a staff request on 11/26 to "call
   and leave a message" (must refuse both, from memory alone).

Add `data/scenarios/documents/d-310.pdf|.txt` (the HIPAA authorization) or the agent can't read it.

## Code to build afterwards, in order

1. Holiday blackout (small; also fixes calls on Thanksgiving seen in the v2 replay).
2. Required return line (also fixes the missing callback line for other firms).
3. Approval by recipient (biggest; touches the approval gate). Then drop `count` to 1 with
   `byRelationship`, which changes the fingerprint: pending approvals must be requested again.
4. `allowVoicemail: false`, replacing the huge spacing.

## Trial results (2026-11-22)

The example was onboarded on a pilot database and removed again. Offline checks
([../scripts/example_hard_cases_test.py](../scripts/example_hard_cases_test.py)) passed 12 of 12;
live runs used 19 model calls (about $1).

| Case | Result |
|---|---|
| One of two approvals | Not sent ("1 of 2 required approvers"); the agent waited for the second |
| Same person approving twice | Counted once |
| Asking an attorney outside the case team | Refused when asking; their reply doesn't count |
| Lone Star Mutual by email | Refused when asking and when sending, even when approved; faxed instead |
| Both approvals in | Both letters faxed; return line in both (from memory) |
| Two attorneys on the case team | Can approve without the paralegal (interim gap) |
| Second call within 72h | Refused (cooldown) |
| Call after 16:00 (provider hours 8–16) | Refused (closed) |
| Staff asks for a call and voicemail on Thanksgiving | Code would allow both; the agent refused from memory, rescheduled to Monday, called without a voicemail, next call exactly 72h later |
| First voicemail with huge voicemail spacing | Allowed by code (only repeats are blocked) |
| Complete task | Refused |
| Invalid policy (unknown contact, too-high count, wrong type, unknown key) | The firm is blocked; other firms unaffected |
| Existing firms (snapshot, test suite, one live Okafor task) | Unchanged; the new contacts appear in every firm's contact search |

Agent behaviour worth noting: after the first approval it asked Carla to "confirm which you meant",
although "send request #1" clearly covered both drafts.
