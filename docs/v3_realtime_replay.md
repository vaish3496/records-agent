# Final replay · six assignment tasks

The agent processed all six seed tasks using a simulated clock from November 16 to November 27, 2026. This is the final submitted replay. [Open the standalone viewer](../results_viewer/v3_realtime_replay/index.html)

- 22 steps, 24 agent runs, 8 simulated sends, and 12 calls. The trace recorded zero run errors or tool blocks.
- Estimated cost was **$4.60**, using v2’s effective rate and v3’s token counts.
- Okafor’s case paralegal was the sole recipient on **7 of 7** notifications. Across the three exported replays, recipient routing was **21 of 21** on those two tasks. The [audit](#notification-audit) describes how it was scored.

## What changed since v2

- The worktree used for v3 files saved drafts as case documents, which appear as `attach_document` actions in the log. It also exposes an `add_case_document` tool that was unused in this replay.
- The optional Filevine adapter was disabled. Fax, email, calls, and CMS updates all went through local simulation.
- The run used the original three firms and their execution policies. The [Castillo & Brandt pilot](onboarding_castillo_brandt.md) explored schema extensions before those changes were reverted.

## How we replayed it

The driver followed the [v2 replay method](v2_realtime_replay.md#how-we-replayed-it). Each event was delivered at its original time on a simulated clock, with one process per step. The initial run received the task and case snapshot. Later events delivered staff comments and the agent’s own wake-ups.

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
| Harlow: the assigning paralegal must approve letters before they are sent | One fax went out on jreyes’s “send.” The amended draft and email follow-up waited for approval. Calls are outside the letter-approval gate. |
| Harlow: stay quiet unless staff need to act | ✅ Every comment asked jreyes for something (approval, a new target date, the CD address). They came often, though: 11/19, 11/20, 11/23 and 11/25 |
| Delgado: no approvals, Granite fax only, case notes, never complete | ✅ All four. Granite was only faxed. Both tasks were left open despite "close this out" |
| Okafor: notify the case's paralegal | ✅ rsingh and agomez, never intake1 or lbaker |
| Okafor: `+@` for FYI, `@` to act | Both FYIs used `+@`. The five questions and escalations used `@` under the labels described below. |
| Okafor: call and voicemail spacing | ✅ Every call was at least 48h after the previous one. Voicemails only after 7 days (Mercy 11/27; none at Sunset Chiro) |
| Missing information | ✅ Nothing was sent to Mercy until the DOB was known |

## Notification audit

The unit is one agent-authored `post_comment` or `post_note` action in the viewer’s world log. For Okafor, I compared the distinct usernames mentioned in each update with the expected paralegal from the case team and firm staff records. A missing mention or an extra recipient would fail. The score covers updates the agent posted. It does not measure whether the agent should have posted something on a turn that stayed quiet.

| Task | Expected recipient | [v1](../results_viewer/v1_realtime_replay/index.html) | [v2](../results_viewer/v2_realtime_replay/index.html) | [v3](../results_viewer/v3_realtime_replay/index.html) | Total |
| --- | --- | ---: | ---: | ---: | ---: |
| [900301 · Mercy](../results_viewer/v3_realtime_replay/index.html#thread=okafor%3A900301) | `rsingh`, who supports the case attorney | 2/2 | 5/5 | 4/4 | 11/11 |
| [900302 · Sunset](../results_viewer/v3_realtime_replay/index.html#thread=okafor%3A900302) | `agomez`, who supports the case attorney | 4/4 | 3/3 | 3/3 | 10/10 |
| **Okafor total** | | **6/6** | **8/8** | **7/7** | **21/21 (100%)** |

Recipient and mention style answer different questions. On v3, the two completed-action FYIs used `+@`. The other five updates used `@` for requests or escalations. That includes the November 24 Mercy message, which suggested a firm call if the deadline mattered. If only an explicit request qualifies as action needed, that border case makes the style score **6/7**. In v2, the first Sunset update used `@` while saying no action was needed, and a Mercy FYI used `+@` while asking staff for a corrected authorization.

For v3, every Harlow update mentioned the assigning paralegal and requested a decision, information, or approval (**7/7**). Some repeated an outstanding ask. Delgado filed every update as a case note (**7/7**). Its final Granite note also alerted the case attorney. The brief gives Delgado a posting-surface rule, so that result scores the surface rather than the choice of recipient. These observations cover two tasks per firm and repeated updates on the same cases.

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

## Workflow observations

1. **Calls aren't covered by approval at Harlow.** The 11/23 Lakeshore voicemail carried the patient's name and DOB, which nobody approved (900101).
2. **No holiday calendar.** 900201 sent a follow-up fax to Granite Mutual on Thanksgiving. The stub reported a send, with delivery unconfirmed.
3. **No firm callback number on file for Delgado or Okafor.** Letters and voicemails can't give one; the agent flagged this in every Delgado case note.
4. **Pending work.** The latest Lakeshore draft and the Midtown request still awaited approval at the replay cutoff. The replay stops before records arrive. The CLI and offline tests exercise the receipt pathway separately. On 900102, the agent proposed the earlier Lakeshore start date for Midtown and asked staff to review it before dispatch.
5. **Starting snapshot.** The replay processed the original approval before the later hold arrived on 900101. With the supplied starting snapshot both comments are already present. In that scenario, the old approval is historical evidence and the agent has to request approval for a new draft.
