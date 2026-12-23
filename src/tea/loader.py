from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

# Planner ordering compares due dates as strings, so only zero-padded ISO forms
# without a UTC offset are safe to accept.
_DUE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?", re.ASCII)


def _parse_id(value: Any, idx: int, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)) or value == "":
        raise ValueError(f"task {idx}: {field} must be a non-empty string or integer, got {value!r}")
    return str(value)


def _parse_due_date(value: Any, idx: int) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, str) and _DUE_DATE.fullmatch(value):
        try:
            datetime.fromisoformat(value)
            return value
        except ValueError:
            pass  # right shape, impossible date: fall through to the error below
    raise ValueError(f"task {idx}: due_date must be YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS], got {value!r}")


def _parse_task(task: Any, idx: int) -> Dict[str, Any]:
    if not isinstance(task, dict):
        raise ValueError(f"task {idx}: must be an object, got {task!r}")

    task_id = task.get("id")
    title = task.get("title")
    if title is None:
        title = "Untitled task"
    elif not isinstance(title, str):
        raise ValueError(f"task {idx}: title must be a string, got {title!r}")
    dependencies = task.get("dependencies")
    if dependencies is None:
        dependencies = []
    elif not isinstance(dependencies, list):
        raise ValueError(f"task {idx}: dependencies must be a list of task ids, got {dependencies!r}")

    return {
        "id": None if task_id is None else _parse_id(task_id, idx, "id"),
        "title": title,
        "due_date": _parse_due_date(task.get("due_date"), idx),
        "dependencies": [_parse_id(dep, idx, "dependency") for dep in dependencies],
    }


def load_tasks(path: Path) -> List[Dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("tasks file must be a list of tasks")
    tasks = [_parse_task(task, idx) for idx, task in enumerate(data, start=1)]

    taken: set[str] = set()
    for idx, task in enumerate(tasks, start=1):
        if task["id"] is not None:
            if task["id"] in taken:
                raise ValueError(f"task {idx}: duplicate id '{task['id']}'")
            taken.add(task["id"])

    for idx, task in enumerate(tasks, start=1):
        if task["id"] is None:
            number = idx
            while f"task-{number}" in taken:
                number += 1
            generated = f"task-{number}"
            task["id"] = generated
            taken.add(generated)
    return tasks
