# Audit and Remediation Plan: Temporal Executive Agent

Third pass. Audit date: 2026-12-23. Baseline commit: `816e556` (`main`). Work branch: `audit/third-pass`.

Earlier passes, with their full records:

- First (PR #1, `git show 4a6ff48:AUDIT_AND_PLAN.md`): F1-F5, silent dependency violations, unvalidated input, tracebacks, truncating writes, broken setup.
- Second (PR #3, `git show 816e556:AUDIT_AND_PLAN.md`): F8, F17, F9, unknown fields dropped, input overwritten, forged plan lines.

Finding IDs continue from them.

## 1. Platform Intent and Definition of Good and Successful Completion

**Intent** (README.md, SPEC.md, PLAN.md, memory/constitution.md): a planner whose plans are "explainable, auditable, and human-controlled". SPEC.md and PLAN.md also call for persistent state, replanning and deltas, which are not built (F6).

**Implemented:** `tea plan --tasks <file.json> --out <dir>`. Flow: `cli.main` -> `loader.load_tasks` -> `planner.sequence_tasks` -> `planner.write_plan` -> `state.json` + `plan.md`.

### a. Core outcome

- Every input task appears exactly once in `state.json` and `plan.md`; task text adds no line to `plan.md`.
- No task precedes a prerequisite unless that is impossible, and then the output says so.
- A reader of `plan.md` alone can tell which entry each dependency and warning refers to, for ids made of ordinary printable text (F29). A field warning lists up to ten tasks.

### b. Reliability and failure semantics

- Bad input or unwritable output: exit 1, one plain line, nothing written.
- A failed write leaves the previous files intact. Same input gives the same order.

### c. Data and boundary guarantees

- Input is validated at load. Nothing is silently reinterpreted or dropped.
- The tool never overwrites its own input. UTF-8 regardless of locale.

### d. Operational verification

- `pytest`, `ruff check` and `mypy src` pass; the README quickstart and `make venv install test run` work on a fresh clone.

## 2. Baseline Health (commit `816e556`)

| Check | Result |
| --- | --- |
| `pytest`, Python 3.12.8 and fresh copies on 3.11 and 3.10 | 83 passed on each |
| `ruff check src tests` | All checks passed |
| `mypy src` | no issues in 5 source files |
| `ruff format --check src tests` | 3 files would be reformatted |
| Fresh clone: quickstart, `make venv install test run` | all pass |
| 6,000 random task files through the CLI | no crash, no multi-line error |

## 3. Prioritized Findings

Line numbers refer to commit `816e556`.

| ID | Severity | Status | Category | Location | Gap / Failure Mode | Proposed Fix | Verification Method |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F27 | P1 | COMPLETED | Explainability | `src/tea/planner.py:180-188` | `plan.md` refers to ids it never shows. The sample prints `after task-1, task-2`; `task-1` is entry 2, so a reader picks the wrong one. | Show each entry's id. | `pytest tests/test_contract.py` (F27 cases, red then green) |
| F28 | P1 | COMPLETED | Correctness | `src/tea/loader.py:19-30`, `:105` | The unknown-field warning says `in task 1`, meaning input position, under a list numbered by plan order. It points at a different task. | Name the task by id. | `pytest tests/test_contract.py` (F28 cases, red then green) |
| F19 | P1 (was P2) | COMPLETED | Silent failure | `src/tea/loader.py:80` | A repeated key keeps the last value. A second `"dependencies": []` erased the first and put `Deploy` before `Build`, exit 0, no warning. Same class as F8. | Warn for each repeated key; keep exit 0. | `pytest tests/test_contract.py` (F19 cases, red then green) |
| F6 | P1 | OPEN DECISION | Intent gap | `src/tea/planner.py:156-197` | Replanning, deltas and history do not exist. README says so. | OD-1 | n/a |
| F7 | P1 | OPEN DECISION | Scheduling policy | `src/tea/planner.py:23-26`, `:105-113` | Undated tasks go first; blockers do not inherit urgency. README documents this. | OD-2 | n/a |
| F10 | P2 | DEFERRED | Performance | `src/tea/planner.py:105-113` | O(n^2). 5,000 independent tasks take 2.8s, 20,000 take 47s. | Kahn's algorithm with a heap. | Timing test |
| F11 | P2 | DEFERRED | CI blind spot | `.github/workflows/ci.yml:14-20` | Only `pytest`, only 3.11. | Add `ruff check`, `mypy src`, version matrix. | CI run |
| F12 | P3 | DEFERRED | Cosmetic | `src/tea/planner.py:188` | Double space before the details. | Drop it. | Unit test |
| F13 | P3 | DEFERRED | Hygiene | `src/tea/*.py`; `tests/test_tea_cli.py:4-6` | Format drift; `sys.path` hack; unfilled `.specify` constitution. | Clean up. | Checks |
| F14 | P3 | DEFERRED | Scheduling | `src/tea/planner.py:106-110` | A task with an unknown dependency waits until nothing else is ready. | Treat it as non-blocking. | Unit test |
| F15 | P3 | DEFERRED | Input | `src/tea/loader.py:80` | A UTF-8 byte order mark is rejected, with a clear error. | `utf-8-sig`. | Unit test |
| F16 | P3 | DEFERRED | Scheduling | `src/tea/planner.py:67-84` | Forced order in a cycle may break extra edges (minimum is NP-hard). | None without need. | n/a |
| F18 | P3 | OPEN DECISION | Scheduling policy | `src/tea/planner.py:23-26` | A date-only deadline sorts before any time that day. | OD-6 | n/a |
| F20 | P3 | DEFERRED | Failure semantics | `src/tea/cli.py:44-47` | Closing stdout early prints `BrokenPipeError` after the files are written. | Handle it. | Subprocess test |
| F21 | P3 | DEFERRED | Auditability | `src/tea/planner.py:178` | `plan.md` has no run id. | Add it. | Unit test |
| F22 | P3 | DEFERRED | Correctness | `src/tea/loader.py:95-104` | A dependency on a not-yet-generated id can bind after an id collision. | Resolve against explicit and position ids only. | Unit test |
| F23 | P3 | DEFERRED | Output | `src/tea/planner.py:117-153` | Both outputs linked to one file: only one survives. | Refuse. | Unit test |
| F24 | P3 | DEFERRED | Ordering | `src/tea/planner.py:23-26` | `09:30:00` sorts after `09:30`. | Normalise precision. | Unit test |
| F25 | P3 | DEFERRED | Output | `src/tea/planner.py:188` | HTML in a title is written verbatim. | Escape `<`. | Unit test |
| F26 | P3 | DEFERRED | Data loss | `src/tea/cli.py:34-39` | On macOS, `--tasks /dev/stdin` redirected from an output file is not detected. | Compare inodes. | Subprocess test |
| F29 | P3 | DEFERRED | Explainability | `src/tea/planner.py` (`_plan_id`); `src/tea/loader.py` (warnings) | Ids with control characters, backslashes or non-breaking spaces print differently in entries and warnings; ids `a`, `b` and `a, b` make `after a, b` ambiguous. | Render ids one way everywhere. | Unit test |

## 4. Selected Single-Run Remediation Batch

In order: F27, F28, F19. F10 stays P2: the slow sizes are far beyond the repo's sample use.

An independent review of the batch found no P0/P1 defect. It did find that field warnings still hid all but one task, that a lone-surrogate id had stopped working, and that three broken variants of the repeated-key warning passed the tests. All are fixed.

## 5. Deferred Backlog and Open Product Questions

Deferred: F10-F16, F20-F26, F29.

- **OD-1: replanning and deltas (F6).** Define what a delta contains, where history lives and how completion is expressed.
- **OD-2: ordering policy (F7).** Recommendation: a task's effective due date is the earliest among its own and those of everything it blocks; tasks with none go last.
- **OD-3: should warnings fail the run?** All warnings exit 0. A strict mode is a contract change.
- **OD-4: numeric UTC offsets** are rejected because ordering compares strings.
- **OD-6: date-only deadlines (F18).** Start or end of that day?

## 6. Final Health vs Baseline

| Check | Baseline `816e556` | Final |
| --- | --- | --- |
| Tests, Python 3.12.8 | 83 passed | 90 passed |
| Tests, fresh copy, Python 3.11 and 3.10 | 83 passed | 90 passed |
| `ruff check src tests` | pass | pass |
| `mypy src` | 0 errors | 0 errors |
| `ruff format --check` | 3 files | 3 files (same pre-existing three) |
| Fresh clone: quickstart, `make venv install test run` | pass | pass |

Local runs on macOS. CI runs when this branch is pushed or opened as a PR.

## 7. Residual Risk

- `plan.md` entries changed format: each now carries `id ...` inside the parentheses. Anything that parses `plan.md` needs checking; `state.json` is unchanged.
- From earlier passes: the two outputs are replaced one at a time; a writable file in a read-only directory fails; custom extended attributes and hard links are not preserved; Windows is untested.
