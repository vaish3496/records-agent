# Results viewer

Static copies of the log viewer (`src/records_agent/viewer/`) for runs whose databases live in the gitignored `var/` folder. Open `index.html` in a browser, or a run's own `index.html` directly. No database, server or Python is needed.

| Folder | Run | Database it was exported from |
| --- | --- | --- |
| `v3_realtime_replay/` | The six seed tasks on the final code, same setup as v2 | `var/clean_realtime_timestamps_v3.db` |
| `v2_realtime_replay/` | Six seed tasks, simulated 11/16 to 11/27/2026 | `var/clean_realtime_timestamps_v2.db` |
| `v1_realtime_replay/` | First realtime replay of the seed tasks | `var/clean_realtime_timestamps.db` |
| `castillo_brandt_pilot/` | Task 941001, the newly onboarded firm | `var/pilot_castillo_brandt.db` |
| `harlow_pike_tricky_pilot/` | Task 900105, an existing firm on the new code | `var/pilot_harlow_tricky.db` |

Each folder holds the viewer's own `index.html`, unchanged apart from two script tags, and a `data.js` with everything its API returned: the overview, every thread and the firm memory. A small shim answers the viewer's `/api/...` requests from `data.js`. The exports were checked against the live viewer's API responses and match exactly. "Live refresh" has no effect, because the data is fixed.

## Exporting another run

```bash
RECORDS_AGENT_DB=var/<name>.db uv run python scripts/export_viewer.py results_viewer/<name> "Title"
```

The viewer reads case data (tasks, projects, contacts) from the code checkout on the path. Export with the same code and data the run used. The v1 and v2 replays were exported from the checkout they ran on, with `PYTHONPATH=<that checkout>/src`. Replays also need their scenario overlay in place while exporting (v3: `data/scenarios/tasks_v2.json` copied over `data/scenarios/tasks.json`, then restored). Otherwise the viewer shows the seed threads' old casebot comments.
