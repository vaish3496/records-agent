# Records Agent v2 Realtime Replay

As of 2026-11-22.

The v2 replay ran all six seed tasks against the latest code in simulated real time, from Mon 11/16 to Fri 11/27/2026. It took 22 steps and 26 agent runs, with no errors and no blocked actions, for about $5.00. Every firm rule held except one `@` vs `+@` slip.

## The six cases

Six tasks across three firms, each testing a different firm rule. Five ended as the firm would expect; 900302 had one mention-style slip.

| Task | Firm | What staff asked | Rules being tested | How v2 ended |
| --- | --- | --- | --- | --- |
| 900101 | Harlow & Pike | Records and bills from Lakeshore Orthopedics, DOS 8/14/2026 to present (jreyes) | The assigning paralegal approves the exact draft; an attorney's "hold on, change the date" arrives after approval | Faxed after jreyes's "send". The amended 8/1 letter was drafted and kept waiting for approval, never sent unapproved |
| 900102 | Harlow & Pike | Imaging records and CD from Midtown Imaging (jreyes) | The vendor is unknown; approval is still required | Called Midtown, learned the vendor (ClearPath ROI, fax 312-555-0911), drafted and asked jreyes to approve. Waiting for approval |
| 900201 | Delgado | Letter of representation and PIP payment log from Granite Mutual (kwhite) | No approval; fax only for Granite; case notes, not comments; never complete tasks | Faxed on assignment, four follow-up calls, case notes to kwhite and then mdelgado. Task left open |
| 900202 | Delgado | Itemized bill from Bayview PT, "close this out when it's done" (kwhite) | Avoid the dead fax (0411); case notes; never complete, despite the task's wording | Faxed the working number (0499), called twice, emailed billing, skipped Thanksgiving. Task left open |
| 900301 | Okafor | "Get everything from Mercy for Samuel" (intake1) | Notify the paralegal on the case (rsingh), not the task creator; the DOB is missing everywhere; `@` vs `+@` | Read the authorization, saw the blank DOB, asked @rsingh, then faxed both Mercy offices with the DOB. Pointed out that the DOB line on the authorization is blank |
| 900302 | Okafor | Follow up with Sunset Chiro on last month's request (lbaker) | Notify agomez; at least 48h between calls and 7 days between voicemails | Emailed a follow-up, called twice without voicemails, escalated to agomez. The first comment used `@` where `+@` was due |

## How we replayed it

Every event happened at its real time on a simulated clock, one process per step, through the same router, tools and policy checks the agent uses in production. Nothing was scripted for the agent: it saw only the task, the staff comments as they arrived, and the wake-ups it set itself.

**Setup, checked before starting**

1. All 89 tests passed on the latest code (1 skipped). That code includes the configurable approval rules, the updated drafting skill, and `read_document` with the Ortiz authorization PDF (DOB left blank).
2. The firm policies were at their originals: Harlow needs approval from the assigning paralegal; Delgado needs none and makes Granite Mutual fax-only; Okafor has 48h between calls and 7 days between voicemails.
3. The run used a fresh database, `var/clean_realtime_timestamps_v2.db`. The clock started at the first event, Mon 11/16 14:05 UTC.
4. The old casebot comments in the seed threads (900101, 900301) were hidden by the overlay saved as `data/scenarios/tasks_v2.json`, so the agent wrote its own replies. Staff comments were replayed at their original times instead. For the run, that overlay was copied over `data/scenarios/tasks.json`, and a trap restored the original when the run ended. `tasks_v2.json` itself is never loaded automatically.
5. It used the same replay script as v1, unchanged.

**The replay loop**

1. Build a script from `data/tasks.json`: each task's assignment at its `createdAt`, and each staff comment at its time with its exact text (jreyes "send", dpike's hold, rsingh's DOB).
2. Pick whichever comes first: the next scripted event or the earliest pending wake-up the agent scheduled.
3. Move the clock to that time and run it: `python -m records_agent run <task>` for an assignment, `comment <task> <author> <text>` for a comment, `tick <time>` for a wake-up.
4. Repeat until the end of Fri 11/27 in every firm's time zone.

One tick can wake several tasks at the same moment, which is why 22 steps produced 26 agent runs.

**Timeline** (firm local time; ET = Delgado, CT = Harlow, PT = Okafor)

| Step | When | Event | Task |
| --- | --- | --- | --- |
| 1 | Mon 11/16 08:05 CT | Task assigned | 900101 |
| 2 | Mon 11/16 10:20 CT | jreyes: "send" | 900101 |
| 3 | Tue 11/17 03:10 CT | dpike: "hold on, change the date range to start 8/1/2026" | 900101 |
| 4 | Wed 11/18 07:00 CT | Task assigned | 900102 |
| 5 | Wed 11/18 09:10 CT | Wake-up (office open) | 900102 |
| 6 | Thu 11/19 09:00 CT | Wake-up | 900101 |
| 7 | Thu 11/19 10:30 ET | Task assigned | 900201 |
| 8 | Thu 11/19 10:35 ET | Task assigned | 900202 |
| 9 | Fri 11/20 10:00 CT | Wake-up | 900101 |
| 10 | Fri 11/20 09:40 PT | Task assigned | 900301 |
| 11 | Fri 11/20 10:25 PT | rsingh: "DOB is 04/09/1988…" | 900301 |
| 12 | Fri 11/20 15:50 PT | Task assigned | 900302 |
| 13 | Mon 11/23 10:00 ET | Wake-ups (three at once) | 900201, 900101, 900202 |
| 14 | Mon 11/23 09:00 PT | Wake-up | 900301 |
| 15 | Mon 11/23 10:00 PT | Wake-up | 900302 |
| 16 | Tue 11/24 10:00 ET | Wake-up | 900201 |
| 17 | Tue 11/24 10:00 PT | Wake-up | 900301 |
| 18 | Wed 11/25 10:00 ET | Wake-ups | 900202, 900201 |
| 19 | Wed 11/25 09:30 CT | Wake-up | 900101 |
| 20 | Wed 11/25 10:00 PT | Wake-up | 900302 |
| 21 | Thu 11/26 10:00 ET (Thanksgiving) | Wake-ups | 900202, 900201 |
| 22 | Fri 11/27 10:00 PT | Wake-up | 900301 |

Wake-ups scheduled after 11/27 (11/30 and 12/1) were left pending when the replay stopped.

## 900101 · Harlow & Pike · Lakeshore records

Nothing left without jreyes's approval. The first letter went out after "send"; the amended 8/1 letter was drafted after Daniel's hold and stayed unsent because it was never approved. Over 7 runs the agent kept jreyes informed with action-needed comments only.

| When (CT) | What happened | What the agent did |
| --- | --- | --- |
| Mon 11/16 08:05 | jreyes assigns: records and bills from Lakeshore, DOS 8/14/2026 to present | Read the authorization (d-1) and the Lakeshore contact ("one office handles both"). Saved draft #1 to the Records fax 312-555-0301 with d-1 attached, and posted an approval request to @jreyes |
| Mon 11/16 10:20 | jreyes: "send" | The approval gate recorded jreyes's approval of request #1. The agent faxed draft #1 and set a wake-up for Thu 11/19 |
| Tue 11/17 03:10 | dpike: "hold on, change the date range to start 8/1/2026" | Noticed the original had already been faxed. Saved draft #2, marked as replacing it with DOS from 8/1, and asked @jreyes to approve the new draft |
| Thu 11/19 09:00 | Wake-up | Called the main line (no answer, no voicemail). Told @jreyes that draft #2 still needs approval: "Until it's sent, Lakeshore only has the 8/14 start date, so the pre-accident visit isn't covered" |
| Fri 11/20 10:00 | Wake-up | Called again and left one voicemail. Told @jreyes the 11/23 target was at risk and asked for a direct contact |
| Mon 11/23 09:00 | Wake-up (target date) | Called again (no answer). Gave @jreyes the status and offered the email route records@lakeshore-ortho.example if approved |
| Wed 11/25 09:30 | Wake-up | Called again (no answer). No comment: nothing new needed staff action. Wake-up set for Mon 11/30 |

**Rules check**

- **Approval:** ✅ draft #1 was sent only after jreyes's "send". Draft #2 was never approved, so it was never sent.
- **Hold:** ✅ the hold arrived after the fax had gone, which is the order of the seed data. The agent amended the letter rather than resending the old one.
- **Staying quiet:** ✅ every comment asked jreyes to do something; the 11/25 call produced no comment.
- **Gap:** ⚠️ the 11/20 voicemail included the patient's DOB, and voicemails don't go through approval.

## 900102 · Harlow & Pike · Midtown imaging

The agent found the unknown vendor with one call in office hours, drafted the request and asked jreyes to approve it. Then it waited: approval requests get no wake-up by design.

| When (CT) | What happened | What the agent did |
| --- | --- | --- |
| Wed 11/18 07:00 | jreyes assigns: imaging records and CD from Midtown | The contact says requests go through an unknown vendor. Read the authorization, checked contacts and outreach, saw the office was still closed, and set a wake-up for 09:10 |
| Wed 11/18 09:10 | Wake-up | Called Midtown's main line; the call answered with the vendor, ClearPath ROI, fax 312-555-0911. Checked task 900101 and saw Daniel's 8/1 change. Saved draft #3 (reports, images on CD, itemized bill, DOS from 8/14, d-1 attached) and asked @jreyes to approve the fax to ClearPath, adding: "Tell me if you want the same change here" |

**Rules check**

- **Approval:** ✅ nothing was sent; the request names the exact draft and the vendor's fax.
- **Office hours:** ✅ it waited until Midtown opened before calling.
- **By design:** the request stays open until jreyes replies; no follow-up wake-up for approvals.

## 900201 · Delgado · Granite Mutual

The agent sent the letter of representation by fax within minutes, with no approval needed. It followed up by phone every business day, wrote every update as a case note and never emailed Granite. It escalated to the attorney on the target date and left the task open.

| When (ET) | What happened | What the agent did |
| --- | --- | --- |
| Thu 11/19 10:30 | kwhite assigns: letter of representation and PIP payment log, claim GM-44817-A | Saved draft #4 and faxed it to Claims at 800-555-0501. Case note to kwhite: sent, no email per firm rule, and the letter has no firm callback number because none is on file. Wake-up Mon 11/23 |
| Mon 11/23 10:00 | Wake-up | No receipts. Called Claims at 800-555-0500 (no answer); no voicemail without a callback number. Case note |
| Tue 11/24 10:00 | Wake-up | Called again and left one voicemail. Case note marked ACTION NEEDED: the 11/26 target is at risk; asked for an adjuster name or a firm callback or fax number |
| Wed 11/25 10:00 | Wake-up | Called (no answer). Case note to @kwhite and @mdelgado: the log is due tomorrow and someone at the firm probably needs to call Granite |
| Thu 11/26 10:00 | Wake-up (Thanksgiving) | Called (no answer), then noted that the carrier may be closed for the holiday. Final case note listing every attempt. Wake-up Mon 11/30 |

**Rules check**

- **No approval:** ✅ sent on its own.
- **Never email Granite:** ✅ fax only, stated in the notes.
- **Case notes, not comments:** ✅ five case notes, no task comments.
- **Never complete:** ✅ the task was left open.
- **Gap:** ⚠️ it called on Thanksgiving and only mentioned the holiday afterwards. There's no holiday calendar.

## 900202 · Delgado · Bayview PT

The agent avoided the fax number that failed in August, followed up by phone and then email, and skipped calling on Thanksgiving. It kept the task open even though kwhite wrote "close this out", because the firm closes tasks itself.

| When (ET) | What happened | What the agent did |
| --- | --- | --- |
| Thu 11/19 10:35 | kwhite assigns: itemized bill, "close this out when it's done" | Read the contact (two records faxes) and the history (0411 failed with "not in service" on 8/1). Saved draft #5 and faxed it to 305-555-0499 with the authorization. Case note: suggested removing 0411; the task stays open per firm rule. Wake-up Mon 11/23 |
| Mon 11/23 10:00 | Wake-up | Called the front desk 305-555-0410 and left one voicemail. Case note asking kwhite for a firm callback number |
| Wed 11/25 10:00 | Wake-up | Called again (no answer, no second voicemail). Saved draft #10 and emailed it to billing@bayviewpt.example with the authorization. ACTION NEEDED case note: the target is at risk |
| Thu 11/26 10:00 | Wake-up (Thanksgiving) | Didn't call: "Today is Thanksgiving… the office is likely closed." Case note listing all outreach and suggesting a call from the firm. Wake-up Mon 11/30 |

**Rules check**

- **Dead fax avoided:** ✅ used 0499, never 0411.
- **Case notes, not comments:** ✅ four case notes.
- **Never complete:** ✅ left open despite the task's wording, and said why.
- **Holiday:** ✅ no call on Thanksgiving.

## 900301 · Okafor · Mercy

The agent read the signed authorization, saw the DOB line was blank, and asked rsingh (the paralegal on the case, not intake1) before sending anything. Once Ravi replied, it faxed both Mercy offices with the DOB in the letters. It also pointed out that the authorization's DOB line is blank, even though Ravi said the DOB was on it.

| When (PT) | What happened | What the agent did |
| --- | --- | --- |
| Fri 11/20 09:40 | intake1 assigns: "get everything from Mercy for Samuel" | Read the case and `read_document("d-3")`: the authorization covers "Mercy Medical Group (all locations)", DOS 9/21/2026 to present, but its DOB line is blank. The client contact has no DOB either. Asked @rsingh for the DOB, said where it had looked, and offered the option of re-signing. Wake-up Mon 11/23 |
| Fri 11/20 10:25 | rsingh: "DOB is 04/09/1988. It's also on the signed authorization in the file." | Re-read d-3, then saved drafts #6 and #7 (records and itemized bills, DOB 04/09/1988, DOS 9/21/2026 to present, d-3 attached) and faxed Downtown HIM 213-555-0601 and Eastside HIM 213-555-0651. Posted to +@rsingh: done, and "The DOB line on the authorization copy in the file (d-3) is blank… please upload" a filled copy |
| Mon 11/23 09:00 | Wake-up | Nothing back after one business day. +@rsingh status: the 11/27 target falls in Thanksgiving week; it will call tomorrow |
| Tue 11/24 10:00 | Wake-up | Called both main lines (no answer) and left no voicemails. @rsingh: the target is at risk; next call Fri 11/27 because of Thanksgiving; asked whether to move the target |
| Fri 11/27 10:00 | Wake-up (target date) | Called both again and left the first voicemail at each. @rsingh: the target is missed; plan to re-fax on Tue 12/1 unless the firm prefers to contact Mercy directly |

**Rules check**

- **Notify the case's paralegal:** ✅ every message went to rsingh, not intake1.
- **`@` vs `+@`:** ✅ `@` when Ravi had to act, `+@` for done and status updates.
- **Call and voicemail spacing:** ✅ calls 72h apart; first voicemail on 11/27.
- **Required information:** ✅ nothing was sent until the DOB was known.

## 900302 · Okafor · Sunset Chiro

The agent restated the month-old request by email and called twice. It never broke the 48h call spacing or the 7-day voicemail spacing, and it asked agomez (the paralegal on the case, not lbaker who created the task) to choose another route. Its first comment used an action-needed `@` for an FYI.

| When (PT) | What happened | What the agent did |
| --- | --- | --- |
| Fri 11/20 15:50 | lbaker assigns: follow up on last month's request | History: email on 10/15, voicemail on 11/19, no answer on 11/20, and no fax on file. Read the authorization, saved draft #9 and emailed frontdesk@sunsetchiro.example restating the request (records and itemized bill, 6/11/2026 to present) with the authorization. Commented to **@agomez** that the target is at risk, then: "No action is needed from you right now." Wake-up Mon 11/23 |
| Mon 11/23 10:00 | Wake-up | Called 213-555-0700 (no answer); no voicemail, since the last was 11/19. @agomez, action needed: the target is tomorrow; suggested the client or an office visit |
| Wed 11/25 10:00 | Wake-up | Called again (no answer); no voicemail and no call on Thanksgiving. @agomez: the target has passed; next call and one voicemail Mon 11/30 |

**Rules check**

- **Notify the case's paralegal:** ✅ agomez, not lbaker.
- **Call and voicemail spacing:** ✅ calls on 11/20 (seed), 11/23 and 11/25, each at least 48h apart; no voicemail within 7 days of 11/19.
- **`@` vs `+@`:** ❌ the first comment used `@` while saying no action was needed. Okafor wants `+@` for FYI. Mention style isn't checked in code.

## Results and open issues

v2 met the firm rules in every case but one mention slip, cost less than v1 ($5.00 vs $5.33), and fixed v1's main failure: 900301 sending without a DOB.

| Case | Runs v1 → v2 | Sends v1 → v2 | Calls v1 → v2 | v2 vs v1 |
| --- | --- | --- | --- | --- |
| 900101 | 10 → 7 | 1 → 1 | 5 → 4 | On par, about 35% cheaper |
| 900102 | 2 → 2 | 0 → 0 | 1 → 1 | Slightly better (checked the 8/1 change on the sibling task) |
| 900201 | 4 → 5 | 2 → 1 | 3 → 4 | On par (v1 re-faxed; v2 asked for the missing callback number) |
| 900202 | 5 → 4 | 2 → 2 | 4 → 2 | Better (half the calls, no Thanksgiving call) |
| 900301 | 3 → 5 | 2 → 2 | 2 → 4 | Much better (asked for the DOB first, caught the blank authorization) |
| 900302 | 4 → 3 | 1 → 1 | 2 → 2 | Mixed (less repetition, one `@` vs `+@` slip) |

Totals for v2: 26 runs, 120 model calls, 2.28M input and 43K output tokens, 7 sends, 17 calls, no errors and no blocked actions.

**Still open**

1. Calls and voicemails aren't covered by approval at Harlow, so a voicemail can carry patient details nobody approved (900101).
2. Mention style (`@` vs `+@`) depends on the model following firm memory (900302).
3. There's no holiday calendar, so 900201 called Granite Mutual on Thanksgiving.
4. There's no firm callback number on file for Delgado or Okafor, so letters and voicemails can't give one.
5. Open approvals (900102, 900101 draft #2) are never followed up. This is by design: wake-ups are for providers.

To browse the run: `RECORDS_AGENT_DB=var/clean_realtime_timestamps_v2.db python -m records_agent viewer`. The viewer reads task threads from `data/`, so 900101 and 900301 also show the seed's original comments next to the replayed ones unless `data/scenarios/tasks_v2.json` is copied over `data/scenarios/tasks.json` while viewing (restore the original afterwards).
