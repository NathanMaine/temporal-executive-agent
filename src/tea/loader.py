from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List


def load_tasks(path: Path) -> List[Dict[str, Any]]:
    data = json.loads(path.read_text())
    if not isinstance(data, list):
        raise ValueError("tasks file must be a list of tasks")
    taken: set = set()
    for idx, task in enumerate(data, start=1):
        explicit = task.get("id")
        if explicit is not None:
            if explicit in taken:
                raise ValueError(f"task {idx}: duplicate id '{explicit}'")
            taken.add(explicit)

    tasks: List[Dict[str, Any]] = []
    for idx, task in enumerate(data, start=1):
        task_id = task.get("id")
        if task_id is None:
            number = idx
            while f"task-{number}" in taken:
                number += 1
            task_id = f"task-{number}"
            taken.add(task_id)
        tasks.append({
            "id": task_id,
            "title": task.get("title", "Untitled task"),
            "due_date": task.get("due_date"),
            "dependencies": task.get("dependencies", []),
        })
    return tasks
