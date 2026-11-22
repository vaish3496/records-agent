# Results viewer

Open [the final v3 replay](v3_realtime_replay/index.html) from a local checkout in your browser. The export includes its data in the adjacent `data.js`. It runs without a database, server, Python, or model key. Use the sidebar to select a task and the tabs to inspect its timeline, drafts, approvals, task thread, or outreach. [All runs](index.html)

| Folder | Run | Database it was exported from |
| --- | --- | --- |
| [v3 realtime replay](v3_realtime_replay/index.html) | Final six-task simulation and [notification audit](../docs/v3_realtime_replay.md#notification-audit) | `var/clean_realtime_timestamps_v3.db` |
| `v2_realtime_replay/` | Six seed tasks, simulated 11/16 to 11/27/2026 | `var/clean_realtime_timestamps_v2.db` |
| `v1_realtime_replay/` | First realtime replay of the seed tasks | `var/clean_realtime_timestamps.db` |
| `castillo_brandt_pilot/` | Historical pilot of a new firm with recipient-specific approvals and closure rules | `var/pilot_castillo_brandt.db` |
| `harlow_pike_tricky_pilot/` | Historical compatibility pilot on the same extension | `var/pilot_harlow_tricky.db` |

Each folder holds the viewer HTML and the exported overview, thread details, and memory snapshots. The browser reads the fixed dataset through the same paths the local viewer uses. The database paths above identify the historical sources. The exports are the review artifacts included in the repository.

## Exporting another run

```bash
RECORDS_AGENT_DB=var/<name>.db uv run python scripts/export_viewer.py results_viewer/<name> "Title"
```

The viewer reads case data (tasks, projects, contacts) from the code checkout on the path. Export with the same code and data the run used. The v1 and v2 replays were exported from the checkout they ran on, with `PYTHONPATH=<that checkout>/src`. Replays also need their scenario overlay in place while exporting (v3: `data/scenarios/tasks_v2.json` copied over `data/scenarios/tasks.json`, then restored). Otherwise the viewer shows the seed threads' old casebot comments.
