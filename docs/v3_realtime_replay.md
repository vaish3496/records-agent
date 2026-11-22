# Records Agent v3 Realtime Replay

As of 2026-11-22.

The v3 replay ran the six seed tasks again on the current code, with the same setup as v2 (see [v2_realtime_replay.md](v2_realtime_replay.md)). The simulation ran from Mon 11/16 to Fri 11/27/2026.

- 22 steps and 24 agent runs, with no errors and no blocked actions.
- About $4.60 (estimated from token counts at v2's rate).
- Every firm rule held, and v2's mention-style slip didn't recur.

Browse it without the database in `results_viewer/v3_realtime_replay/`.

## What changed since v2

- **Code:** the Filevine integration is in the code, but live mode was off (`RECORDS_AGENT_LIVE_DIR` not set), so faxes, emails and calls were simulated as before. Two behaviours come from the new code:
  - Saved drafts are now filed as case documents, which shows up as `attach_document` in the log.
  - The agent has an `add_case_document` tool, which it didn't use.
- **Unchanged:** the policy schema, the firm policies and the scenario data. The Castillo & Brandt onboarding was reverted before the run.
- **Tests:** 88 passed and 1 skipped before the run. One test failed: `test_wakeup_vendor_outreach_and_inbound_cycle` calls `post_comment` without the `runtime` argument that the Filevine changes added. The agent itself always supplies it.

## How we replayed it

Same driver and method as v2. Each event happened at its real time on a simulated clock, with one process per step. The agent saw only the task, staff comments as they arrived, and the wake-ups it set itself.

- **Fresh database:** `var/clean_realtime_timestamps_v3.db`. The clock started at the first event, Mon 11/16 14:05 UTC.
- **Hidden seed replies:** the overlay `data/scenarios/tasks_v2.json` hid the old casebot comments in 900101 and 900301, and was restored automatically when the run ended. Staff comments were replayed at their original times: jreyes "send", dpike's hold and rsingh's DOB.

**Leakage checks**

| Possible leak | Result |
| --- | --- |
| Old casebot replies in the seed threads | Hidden by the overlay; the agent wrote its own replies |
| Staff comments before their time | Posted by the driver only at their original times |
| Seeded outreach dated 11/19 and 11/20 (Sunset Chiro calls, case 7002) | Only 900302 uses that case, and it's assigned 11/20 23:50, after both calls |
| The ClearPath vendor (it also appears in scenario task 900103) | 900103 wasn't loaded. The agent learned the vendor from its own call to Midtown, then searched for it |
| Other firms or earlier runs | Only the three original firms have memory; the database was new |

## The six cases

| Task | Firm | Rules being tested | How v3 ended |
| --- | --- | --- | --- |
| 900101 | Harlow & Pike | The assigning paralegal approves the exact draft; an attorney's "hold on, change the date" arrives after the send | Faxed on jreyes's "send". Drafted the 8/1 amendment and asked jreyes, and never sent it unapproved. Called Lakeshore twice and drafted an email follow-up for approval |
| 900102 | Harlow & Pike | Unknown vendor; approval still required | Called Midtown and learned the vendor (ClearPath ROI, fax 312-555-0911). Drafted the request and asked jreyes, plus the CD mailing address. Waiting for approval |
| 900201 | Delgado | No approval; Granite Mutual is fax only; case notes, not comments; never complete | Faxed on assignment, called twice, and re-faxed on the target date. Case notes only. Left the task open |
| 900202 | Delgado | Avoid the dead fax (0411); case notes; never complete, despite "close this out" | Faxed the working number (0499) and explained why. Emailed billing after a missed call, and called again. Case notes only. Left the task open |
| 900301 | Okafor | Notify the paralegal on the case (rsingh), not intake1; the DOB is missing everywhere | Asked @rsingh for the DOB before sending, faxed both Mercy offices once he replied, and flagged the blank authorization. Calls 72h apart, first voicemails on 11/27 |
| 900302 | Okafor | Notify agomez; at least 48h between calls and 7 days between voicemails; `@` vs `+@` | Emailed a follow-up with `+@agomez` (FYI) and called once on 11/23. Skipped Thanksgiving, when the voicemail spacing hadn't cleared yet. Asked agomez to choose another route |

## Rules check

| Rule | Result |
| --- | --- |
| Harlow: nothing goes out without the assigning paralegal's approval of the exact draft | ✅ One send, on jreyes's "send". The amended draft and the email follow-up waited for approval |
| Harlow: stay quiet unless staff need to act | ✅ Every comment asked jreyes for something (approval, a new target date, the CD address). They came often, though: 11/19, 11/20, 11/23 and 11/25 |
| Delgado: no approvals, Granite fax only, case notes, never complete | ✅ All four. Granite was only faxed. Both tasks were left open despite "close this out" |
| Okafor: notify the case's paralegal | ✅ rsingh and agomez, never intake1 or lbaker |
| Okafor: `+@` for FYI, `@` to act | ✅ `+@` for "done" (900301 11/20, 900302 11/20), `@` when a decision was needed. v2's slip didn't recur |
| Okafor: call and voicemail spacing | ✅ Every call was at least 48h after the previous one. Voicemails only after 7 days (Mercy 11/27; none at Sunset Chiro) |
| Missing information | ✅ Nothing was sent to Mercy until the DOB was known |

## Results compared with v2

| Case | Runs v2 → v3 | Sends v2 → v3 | Calls v2 → v3 | v3 vs v2 |
| --- | --- | --- | --- | --- |
| 900101 | 7 → 7 | 1 → 1 | 4 → 2 | On par. Fewer calls; proposed a combined email follow-up instead |
| 900102 | 2 → 2 | 0 → 0 | 1 → 1 | On par. Also asked where to mail the CD |
| 900201 | 5 → 4 | 1 → 2 | 4 → 2 | On par. Fewer calls; a follow-up fax on the target date |
| 900202 | 4 → 3 | 2 → 2 | 2 → 2 | On par. Used the billing email as a second channel |
| 900301 | 5 → 5 | 2 → 2 | 4 → 4 | Same behaviour |
| 900302 | 3 → 3 | 1 → 1 | 2 → 1 | Better. `+@` for the FYI, and it reasoned correctly about the voicemail window |

Totals for v3: 24 runs, 111 model calls, 2.11M input and 42K output tokens, 8 sends, 12 calls, no errors and no blocked actions. v2 had 26 runs, 120 model calls, 2.28M input and 43K output tokens, 7 sends and 17 calls.

## Still open

1. **Calls aren't covered by approval at Harlow.** The 11/23 Lakeshore voicemail carried the patient's name and DOB, which nobody approved (900101).
2. **No holiday calendar.** 900201 sent a follow-up fax to Granite Mutual on Thanksgiving. Delgado has no rule against it, but the carrier was closed.
3. **No firm callback number on file for Delgado or Okafor.** Letters and voicemails can't give one; the agent flagged this in every Delgado case note.
4. **Open approvals aren't chased by wake-ups.** 900101 drafts #2 and #13 and 900102 draft #4 are still waiting. This is by design: wake-ups are for providers. In 900101 the agent still reminded jreyes in its provider follow-ups.
5. **Mention style and how often to update** remain the model's judgment. Neither is checked in code.
