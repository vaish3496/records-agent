# Assignment explanation

## 1. How the data fits together

```
firms.json ──< staff (username, role, supportsAttorney?)
   │                │
   │ firmId         │ username
   ▼                ▼
projects.json ── team[] (username, role)        contacts.json (shared pool)
   │  client ─────────────────────────────────►  c-1xx  clients
   │  contacts[] (personId, relationship,  ───►  p-2xx  providers / i-3xx insurers
   │              claimNumber?)
   │  documents[] (signed HIPAA/auths)
   │
   ├──< tasks.json (noteId, author, assignee=casebot, targetDate, body, comments[])
   └──< activity.json (past outreach: channel, to=<a phone/email/fax>, outcome)
```

- **The firm sets the rules.** `howTheyWork` is plain-English policy. It applies to every project with that `firmId`.
- **The project sets the people.** Its `team` with roles decides who gets notified. This matters most for Okafor, where `supportsAttorney` links each paralegal to an attorney.
- **Contacts are one global pool**, linked to projects by `personId`. They're where the agent finds out where to send.
- **Activity isn't linked to contacts by ID.** You have to match the `to` value back to a contact's phone, email or fax. It's the agent's memory of what was already tried.
- **Tasks are the work items.** Comment threads can hold approvals, corrections and answers that change what the agent should do.
- **The stubs only cover outgoing actions:** fax, email, call, comment, note, complete task, attach document. Nothing reads data, receives replies or records arriving, schedules a follow-up, or updates a contact.

## 2. The 6 tasks and the catch in each

"Now" is 2026-11-21 02:15 UTC. That's **Friday evening in all three firm time zones** (20:15 Chicago, 21:15 New York, 18:15 Los Angeles), so offices are closed.

| Task | Firm / case | What's asked | Catch |
|---|---|---|---|
| **900101** | Harlow, Lee | Records and bills from Lakeshore | jreyes approved draft v1 ("send"). A day later the attorney asked to change the start date to 8/1. Nothing was sent (no activity record), so the approval no longer covers the right draft. The agent must make **v2 and get jreyes to approve again**. dpike can ask for changes but isn't the approver. It also must not send v1 twice. |
| **900102** | Harlow, Lee | Imaging and CD from Midtown | No fax or email on file. Requests go through an **unknown outside vendor**. The agent has to find the destination (call the main line or ask) before drafting, and still needs jreyes's approval. |
| **900201** | Delgado, Nair | Letter of representation and PIP payment log from Granite Mutual | The contact **has an email address, but the firm says never email them**. Fax only, to 800-555-0501. Send without approval, log a **case note** (not a task comment), and don't complete the task. |
| **900202** | Delgado, Nair | Itemized bill from Bayview PT | (1) The task says "close this out when done", but the firm says **never complete tasks**, so firm policy should win. (2) There are two fax numbers. **0411 failed in August ("not in service")**, so use 0499. (3) An itemized bill is a billing request, so the `billing@` email may be the better channel. |
| **900301** | Okafor, Ortiz | "Everything from Mercy" | (1) Created by `intake1`, but the person to notify is **rsingh**, who supports cokafor, the attorney on the case. casebot's earlier comment wrongly mentioned @intake1. (2) The date of birth is **only in the thread** (04/09/1988); the contact's DOB is null. (3) **Two Mercy locations** are linked, with separate fax lines. (4) "Everything" is vague (records, bills, imaging?). |
| **900302** | Okafor, Kim | Follow up with Sunset Chiro | The request went out 10/15. A voicemail was left 11/19 and a call went unanswered 11/20. The firm wants few calls and voicemails, and the office is open 9–5 Mon–Fri and closed now. So: **no call tonight**. Maybe send a follow-up email, and schedule a call for Monday, probably without a voicemail. Notify **agomez**, not lbaker (who created the task). The target date is Tue 11/24. |

## 3. What the assignment is really testing

1. **Firm policy as data, not code.** "Expectations change over time" means you need a config for each firm: approval rules, where notifications go, mention style, banned channels, whether tasks can be completed, call and voicemail limits. You also need to decide how the plain-English `howTheyWork` becomes that config.
2. **Hard rules enforced in code, not left to the model.** Never email Granite, never complete a Delgado task, never send Harlow items without an approved exact draft. These should be checks the model can't get around, not prompt instructions it might ignore.
3. **Resolving the destination from messy contacts:** stale numbers, missing channels, outside vendors, duplicate locations, and past failures from activity.
4. **Reading the thread.** Approvals, corrections, answers to questions, and who has authority to approve.
5. **State over time and idempotency.** This is a long-running workflow: draft, approve, send, wait, follow up, report. Re-running the agent must not send anything twice.
6. **Choosing who to notify and how:** who, `@` vs `+@`, task comment vs case note, or staying quiet for Harlow.
7. **Rate limits and timing:** business hours in each firm's time zone, and call and voicemail limits that should probably count across all projects, since contacts are shared.
8. **When to ask and when to act:** the vague "everything from Mercy", the unknown Midtown vendor, and the conflicting fax numbers.

The stubs are missing a few things that will likely need adding, and the write-up should say so: ways to read the case data, receive inbound events (approvals, replies, records arriving), schedule a follow-up, update a contact, and look up an outside records vendor.
