"""Minimal example: load the sample data and call a stub. Not a solution."""
import json
from pathlib import Path

import world

DATA = Path(__file__).resolve().parent.parent / "data"


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text())


if __name__ == "__main__":
    tasks = load("tasks.json")["tasks"]
    print(f"{len(tasks)} incoming tasks")
    world.post_comment(tasks[0]["noteId"], "Example comment from casebot.")
    for entry in world.WORLD.log:
        print(entry)
