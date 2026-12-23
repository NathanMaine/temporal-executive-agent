# Temporal Executive Agent

A research agent focused on long-horizon planning, replanning, and temporal reasoning.
Tracks tasks, dependencies, deadlines, and plan deltas over time.

## Quickstart

Requires Python 3.10 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
python -m tea.cli plan --tasks tasks/sample.json --out out
```

Outputs: `out/state.json` (delta-ready state) and `out/plan.md` ordered by due date + dependencies.

`make test` and `make run` do the setup and run the tests or the sample plan.

## Task file

A UTF-8 JSON array of objects. Every field is optional.

| Field | Format |
| --- | --- |
| `id` | String or integer, unique. Generated as `task-N` if omitted. |
| `title` | String (numbers are converted). |
| `due_date` | `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM[:SS[.fff]][Z]`. A space may replace `T`. Numeric offsets such as `+02:00` are rejected. |
| `dependencies` | List of task ids that must come first. |

Invalid input exits with code 1 and a `tea: error:` line. A dependency cycle or an unknown
dependency still produces a best-effort plan with exit code 0, and is listed as a warning on
stderr, in `state.json` and in `plan.md`.
