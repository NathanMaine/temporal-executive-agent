# Temporal Executive Agent

A command-line planner that orders a list of tasks by their dependencies and due dates.
It reads a JSON task file and writes the ordered plan. It runs locally on the Python
standard library, with no model or network calls.

## Quickstart

Requires Python 3.10 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
python -m tea.cli plan --tasks tasks/sample.json --out out
```

`make test` and `make run` do the setup and run the tests or the sample plan.

## Output

- `out/plan.md`: the ordered task list. Each entry shows its id.
- `out/state.json`: run id, timestamp, ordered tasks and warnings.

Each run overwrites both files. A run whose task file is one of them is refused.

## Ordering

- A task comes after the tasks it depends on.
- Among tasks that are ready, the earlier due date goes first. Ties are ordered by title.
- A ready task with no due date goes ahead of ready tasks that have one.
- A task does not take on the urgency of the tasks it blocks.

## Task file

A UTF-8 JSON array of objects. Every field is optional.

| Field | Format |
| --- | --- |
| `id` | String or integer, unique. Generated as `task-N` if omitted. |
| `title` | String (numbers are converted). |
| `due_date` | `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM[:SS[.fff]][Z]`. A space may replace `T`. Numeric offsets such as `+02:00` are rejected. |
| `dependencies` | List of task ids that must come first. |

Other fields are ignored, and each one is named in a warning so that a typo such as
`depends_on` does not pass silently. A key repeated within a task keeps its last value and is
also warned.

Invalid input exits with code 1 and a `tea: error:` line. A dependency cycle or an unknown
dependency still produces a best-effort plan with exit code 0, and is listed as a warning on
stderr, in `state.json` and in `plan.md`.

## Not implemented

Replanning, plan deltas, run history and querying are listed in [PLAN.md](PLAN.md) but not
built. Tasks have no completion status.
