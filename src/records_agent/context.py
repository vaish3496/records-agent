from dataclasses import dataclass


@dataclass(frozen=True)
class TaskContext:
    """Run-scoped context every tool can read (runtime.context)."""

    firm_id: str
    project_id: int
    task_id: int
    thread_id: str
    event_ids: tuple[int, ...] = ()
