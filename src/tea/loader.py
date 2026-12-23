from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

# Planner ordering compares due dates as strings, so only zero-padded ISO forms
# are safe: a "Z" suffix is fine, numeric UTC offsets are not.
_DUE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.(\d{3}|\d{6}))?)?Z?)?", re.ASCII)
_FIELDS = ("id", "title", "due_date", "dependencies")
_LISTED_IDS = 10  # keeps one warning readable when a field is on every task


class _JSONObject(dict):
    """A parsed object that remembers which of its keys appeared more than once."""

    def __init__(self, pairs: List[tuple[str, Any]]) -> None:
        super().__init__(pairs)
        self.repeated: List[str] = []
        if len(self) < len(pairs):
            self.repeated = [key for key, count in Counter(key for key, _ in pairs).items() if count > 1]


def _repeated_key_warnings(data: List[_JSONObject], tasks: List[Dict[str, Any]]) -> List[str]:
    return [
        f"repeated key {key!r} in task {task['id']!r}; only the last value was used"
        for raw, task in zip(data, tasks)
        for key in raw.repeated
    ]


def _unknown_field_warnings(data: List[Dict[str, Any]], tasks: List[Dict[str, Any]]) -> List[str]:
    """One warning per unrecognised field name, so a typo never passes silently."""
    found: Dict[str, List[str]] = {}
    for raw, task in zip(data, tasks):
        for field in raw:
            if field not in _FIELDS:
                found.setdefault(field, []).append(task["id"])
    warnings = []
    for field, ids in found.items():
        label = "task" if len(ids) == 1 else "tasks"
        listed = ", ".join(repr(task_id) for task_id in ids[:_LISTED_IDS])
        more = f" and {len(ids) - _LISTED_IDS} more" if len(ids) > _LISTED_IDS else ""
        warnings.append(f"ignored unknown field {field!r} in {label} {listed}{more}")
    return warnings


def _parse_id(value: Any, idx: int, field: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)) or value == "":
        raise ValueError(f"task {idx}: {field} must be a non-empty string or integer, got {value!r}")
    return str(value)


def _parse_due_date(value: Any, idx: int) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, str) and _DUE_DATE.fullmatch(value):
        try:
            datetime.fromisoformat(value.rstrip("Z"))  # 3.10 rejects "Z"
            return value
        except ValueError:
            pass  # right shape, impossible date: fall through to the error below
    raise ValueError(f"task {idx}: due_date must be YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS[.fff]][Z], got {value!r}")


def _parse_task(task: Any, idx: int) -> Dict[str, Any]:
    if not isinstance(task, dict):
        raise ValueError(f"task {idx}: must be an object, got {task!r}")

    task_id = task.get("id")
    title = task.get("title")
    if title is None:
        title = "Untitled task"
    elif isinstance(title, (int, float)) and not isinstance(title, bool):
        title = str(title)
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


def load_tasks(path: Path, warnings: List[str] | None = None) -> List[Dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_JSONObject)
    if not isinstance(data, list):
        raise ValueError("tasks file must be a list of tasks")
    tasks = [_parse_task(task, idx) for idx, task in enumerate(data, start=1)]

    taken: set[str] = set()
    for idx, task in enumerate(tasks, start=1):
        if task["id"] is not None:
            if task["id"] in taken:
                raise ValueError(f"task {idx}: duplicate id {task['id']!r}")
            taken.add(task["id"])

    # Position-based ids first, so a collision never shifts another task's id.
    colliding = []
    for idx, task in enumerate(tasks, start=1):
        if task["id"] is None:
            generated = f"task-{idx}"
            if generated in taken:
                colliding.append(task)
            else:
                task["id"] = generated
                taken.add(generated)
    number = len(tasks)
    for task in colliding:
        number += 1
        while f"task-{number}" in taken:
            number += 1
        task["id"] = f"task-{number}"
    if warnings is not None:  # after ids are assigned, so warnings can name them
        warnings.extend(_repeated_key_warnings(data, tasks))
        warnings.extend(_unknown_field_warnings(data, tasks))
    return tasks
