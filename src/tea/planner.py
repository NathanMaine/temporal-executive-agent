from __future__ import annotations

import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


def _due_date_key(task: Dict[str, Any]):
    due = task.get("due_date") or ""
    return (due, task.get("title", ""))


def _reachable(start: str, unmet: Dict[str, List[str]]) -> Dict[str, None]:
    seen: Dict[str, None] = {}  # insertion-ordered, so ties resolve the same way every run
    stack = [start]
    while stack:
        for dep in unmet[stack.pop()]:
            if dep not in seen:
                seen[dep] = None
                stack.append(dep)
    return seen


def _source_cycle(remaining: List[Dict[str, Any]], unmet: Dict[str, List[str]]) -> List[Dict[str, Any]]:
    """Tasks of a dependency cycle that waits on nothing outside itself."""
    blocks: Dict[str, List[str]] = {task_id: [] for task_id in unmet}
    for task_id, deps in unmet.items():
        for dep in deps:
            blocks[dep].append(task_id)

    current = remaining[0]["id"]
    while True:
        upstream = _reachable(current, unmet)
        downstream = _reachable(current, blocks)
        # Something we wait on that does not wait on us lies further up; take the deepest.
        further = next((dep for dep in reversed(upstream) if dep not in downstream), None)
        if further is None:
            return [t for t in remaining if t["id"] in upstream]
        current = further


def dependency_warnings(ordered: List[Dict[str, Any]]) -> List[str]:
    """Describe every dependency the given order does not honour."""
    position = {task["id"]: idx for idx, task in enumerate(ordered)}
    warnings: List[str] = []
    for idx, task in enumerate(ordered):
        for dep in task.get("dependencies", []):
            if dep not in position:
                warnings.append(f"task '{task['id']}' depends on unknown task '{dep}'")
            elif position[dep] >= idx:
                warnings.append(f"task '{task['id']}' is listed before its prerequisite '{dep}' (dependency cycle)")
    return warnings


def sequence_tasks(tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    remaining = tasks.copy()
    ordered: List[Dict[str, Any]] = []
    completed_ids: set[str] = set()

    while remaining:
        ready = [t for t in remaining if all(dep in completed_ids for dep in t.get("dependencies", []))]
        if not ready:
            # Cycle or unknown deps: best effort, reported by dependency_warnings().
            pending = {t["id"] for t in remaining}
            unmet = {t["id"]: [d for d in t.get("dependencies", []) if d in pending] for t in remaining}
            ready = [t for t in remaining if not unmet[t["id"]]] or _source_cycle(remaining, unmet)
        ready.sort(key=_due_date_key)
        chosen = ready[0]
        ordered.append(chosen)
        completed_ids.add(chosen["id"])
        remaining.remove(chosen)

    return ordered


def _replace_files(contents: Dict[Path, str]) -> None:
    """Stage every file beside its target, then swap them all in.

    Targets are untouched unless every file was staged successfully. The swaps
    are atomic per file, not as a group.
    """
    staged: List[tuple[Path, Path]] = []
    try:
        for path, text in contents.items():
            target = Path(os.path.realpath(path))  # write through symlinks
            if target.exists() and not os.access(target, os.W_OK):
                raise PermissionError(f"output file is read-only: {path}")
            temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
            staged.append((temp, target))
            with temp.open("w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            if target.is_file():
                shutil.copymode(target, temp)
        for temp, target in staged:
            os.replace(temp, target)
    finally:
        for temp, _ in staged:
            temp.unlink(missing_ok=True)


def write_plan(tasks: List[Dict[str, Any]], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = str(uuid.uuid4())
    timestamp = datetime.now(timezone.utc).isoformat()
    warnings = dependency_warnings(tasks)

    state = {
        "run_id": run_id,
        "generated_at": timestamp,
        "tasks": tasks,
        "warnings": warnings,
    }
    state_path = out_dir / "state.json"

    plan_lines = ["# Plan", ""]
    for idx, task in enumerate(tasks, start=1):
        due = task.get("due_date")
        deps = task.get("dependencies", [])
        meta = []
        if due:
            meta.append(f"due {due}")
        if deps:
            meta.append(f"after {', '.join(deps)}")
        suffix = f" ({'; '.join(meta)})" if meta else ""
        plan_lines.append(f"{idx}. {task.get('title')} {suffix}".rstrip())

    if warnings:
        plan_lines += ["", "## Warnings", ""]
        plan_lines += [f"- {warning}" for warning in warnings]

    plan_path = out_dir / "plan.md"
    _replace_files({state_path: json.dumps(state, indent=2), plan_path: "\n".join(plan_lines)})
    return state_path, plan_path
