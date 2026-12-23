from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence
# Line breaks and other control characters would let task text forge plan entries.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def _one_line(text: str) -> str:
    return _CONTROL.sub(" ", text)


def _plan_id(text: str) -> str:
    # An id with a lone surrogate cannot be encoded; it must not fail the whole plan.
    return _one_line(text).encode("utf-8", "replace").decode("utf-8")


def _due_date_key(task: Dict[str, Any]):
    # Same clock text for "2025-01-05 09:30", "...T09:30" and "...T09:30Z".
    due = (task.get("due_date") or "").replace(" ", "T").rstrip("Z")
    return (due, task.get("title", ""))


def _components(unmet: Dict[str, List[str]]) -> Dict[str, str]:
    """Label every task with its strongly connected component (Kosaraju, iterative)."""
    blocks: Dict[str, List[str]] = {task_id: [] for task_id in unmet}
    for task_id, deps in unmet.items():
        for dep in deps:
            blocks[dep].append(task_id)

    finished: List[str] = []
    seen: set[str] = set()
    for root in unmet:
        if root in seen:
            continue
        seen.add(root)
        stack = [(root, iter(unmet[root]))]
        while stack:
            node, deps_left = stack[-1]
            unseen = next((d for d in deps_left if d not in seen), None)
            if unseen is None:
                stack.pop()
                finished.append(node)
            else:
                seen.add(unseen)
                stack.append((unseen, iter(unmet[unseen])))

    label: Dict[str, str] = {}
    for root in reversed(finished):
        if root in label:
            continue
        label[root] = root
        queue = [root]
        while queue:
            for blocked in blocks[queue.pop()]:
                if blocked not in label:
                    label[blocked] = root
                    queue.append(blocked)
    return label


def _pick_when_stuck(remaining: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Choose a task to force when none is ready (cycle or unknown dependency).

    Only tasks whose cycle waits on nothing outside itself qualify, so a
    dependency between different cycles is never broken. The most urgent such
    cycle goes first. Inside a cycle the choice is a heuristic (fewest unmet
    dependencies, then due date) and may break more edges than the minimum.
    """
    pending = {t["id"] for t in remaining}
    unmet = {t["id"]: list({d: None for d in t.get("dependencies", []) if d in pending}) for t in remaining}
    label = _components(unmet)
    waiting = {label[task_id] for task_id, deps in unmet.items() for d in deps if label[d] != label[task_id]}
    candidates = [t for t in remaining if label[t["id"]] not in waiting]
    urgency: Dict[str, Any] = {}
    for t in candidates:
        key, cycle = _due_date_key(t), label[t["id"]]
        urgency[cycle] = min(key, urgency.get(cycle, key))
    return min(candidates, key=lambda t: (urgency[label[t["id"]]], len(unmet[t["id"]]), _due_date_key(t)))


def dependency_warnings(ordered: List[Dict[str, Any]]) -> List[str]:
    """Describe every dependency the given order does not honour."""
    position = {task["id"]: idx for idx, task in enumerate(ordered)}
    warnings: List[str] = []
    for idx, task in enumerate(ordered):
        for dep in dict.fromkeys(task.get("dependencies", [])):
            if dep not in position:
                warnings.append(f"task {task['id']!r} depends on unknown task {dep!r}")
            elif position[dep] >= idx:
                warnings.append(f"task {task['id']!r} is listed before its prerequisite {dep!r} (dependency cycle)")
    return warnings


def sequence_tasks(tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    remaining = tasks.copy()
    ordered: List[Dict[str, Any]] = []
    completed_ids: set[str] = set()

    while remaining:
        ready = [t for t in remaining if all(dep in completed_ids for dep in t.get("dependencies", []))]
        if ready:
            chosen = min(ready, key=_due_date_key)
        else:
            chosen = _pick_when_stuck(remaining)  # reported by dependency_warnings()
        ordered.append(chosen)
        completed_ids.add(chosen["id"])
        remaining.remove(chosen)

    return ordered


def _replace_files(contents: Dict[Path, str]) -> None:
    """Stage every file beside its target, then swap them all in.

    Regular targets are untouched unless every file was staged successfully. The
    swaps are atomic per file, not as a group. Devices and pipes are written
    directly, since replacing them would destroy them.
    """
    staged: List[tuple[Path, Path]] = []
    try:
        for path, text in contents.items():
            target = Path(os.path.realpath(path))  # write through symlinks
            try:
                existing = target.stat()
            except FileNotFoundError:
                existing = None
            if existing and not stat.S_ISREG(existing.st_mode):
                target.write_text(text, encoding="utf-8")  # a directory fails here, before any swap
                continue
            if existing and not os.access(target, os.W_OK):
                raise PermissionError(f"output file is read-only: {path}")
            temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
            staged.append((temp, target))
            with temp.open("w", encoding="utf-8") as handle:
                if existing:  # match ownership and mode before any content lands
                    if hasattr(os, "chown"):
                        with contextlib.suppress(OSError):
                            os.chown(temp, -1, existing.st_gid)
                    shutil.copymode(target, temp)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
        for temp, target in staged:
            os.replace(temp, target)
    finally:
        for temp, _ in staged:
            temp.unlink(missing_ok=True)


def output_paths(out_dir: Path) -> tuple[Path, Path]:
    return out_dir / "state.json", out_dir / "plan.md"


def write_plan(
    tasks: List[Dict[str, Any]], out_dir: Path, input_warnings: Sequence[str] = ()
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = str(uuid.uuid4())
    timestamp = datetime.now(timezone.utc).isoformat()
    warnings = [*input_warnings, *dependency_warnings(tasks)]

    state = {
        "run_id": run_id,
        "generated_at": timestamp,
        "tasks": tasks,
        "warnings": warnings,
    }
    state_path, plan_path = output_paths(out_dir)

    plan_lines = ["# Plan", ""]
    for idx, task in enumerate(tasks, start=1):
        due = task.get("due_date")
        deps = task.get("dependencies", [])
        meta = [f"id {_plan_id(task['id'])}"]  # what "after" and warnings refer to
        if due:
            meta.append(f"due {due}")
        if deps:
            meta.append(f"after {_plan_id(', '.join(deps))}")
        suffix = f" ({'; '.join(meta)})"
        plan_lines.append(f"{idx}. {_one_line(task['title'])} {suffix}".rstrip())

    if warnings:
        plan_lines += ["", "## Warnings", ""]
        plan_lines += [f"- {warning}" for warning in warnings]

    _replace_files({state_path: json.dumps(state, indent=2), plan_path: "\n".join(plan_lines)})
    return state_path, plan_path
