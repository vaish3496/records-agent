# Records Request Agent: supplementary materials

Everything in this folder is fictional. The names, phone numbers, emails and cases are made up.

## Layout

```
data/
  firms.json        the three firms, their staff and how each firm describes its expectations
  projects.json     cases ("projects"), each with client, team and linked contacts
  contacts.json     people and organizations (providers, insurers, firm staff)
  tasks.json        incoming tasks, each with its comment thread
  activity.json     past outreach on these cases (calls, voicemails, faxes, emails)
stubs/
  world.py          stub functions for the outside world; they only record what was called
  example_run.py    a minimal example of calling the stubs
FILEVINE_PRIMER.md  a short primer on how the case-management system is structured
```

## Notes

- `firms.json` gives each firm's expectations in plain language, the way a firm would tell us. How you turn that into something your system uses is up to you.
- The data is deliberately imperfect. Some contacts are missing details or disagree with each other, and some threads already contain information the agent needs.
- "Now" for the exercise is given in `world.py` as `WORLD_NOW` and can be overridden. Firm time zones are in `firms.json`.
- You can change, extend or wrap the stubs however you like. If you need a capability that isn't there, add a stub for it and say so.


## Running the implementation

The runtime reads the local fixtures and writes to SQLite. The outreach and CMS adapters are simulated. Commands that process agent events use the configured model. The offline test suite uses a scripted model and local stubs.

```sh
uv run pytest -m "not live"
uv run python -m records_agent run 900102
uv run python -m records_agent tick 2026-11-23T09:30:00-06:00
uv run python -m records_agent comment 900102 jreyes "send request #1"
uv run python -m records_agent inbound 900102 p-201 receipt-1 records_received "Imaging and CD index received"
uv run python -m records_agent viewer
```

Use the approval request ID posted in the task thread. In a new database the first request is typically `#1`. Set `RECORDS_AGENT_DB` to use a separate simulation database. To recover a failed event without inserting a new one, run `uv run python -m records_agent drain --retry-failed`.

Enforced firm rules for irreversible actions (sends, calls, task completion) live in [policies/](policies). Everything else is firm memory and agent judgment. See [the architecture](docs/architecture.md#updating-firm-policy) for the split. `data/` is the provided sample data, unedited; extra scenario records are in [data/scenarios/](data/scenarios). Case document contents (e.g. the Ortiz authorization, d-3, with no date of birth) are generated into `data/scenarios/documents/` by `uv run python scripts/make_scenario_documents.py`.
