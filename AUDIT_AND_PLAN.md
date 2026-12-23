# Audit and Remediation Plan: Temporal Executive Agent

Second pass. Audit date: 2026-12-23. Baseline commit: `4a6ff48` (`main`). Work branch: `audit/second-pass`.

The first pass (baseline `42c9272`, merged in PR #1) fixed F1-F5: silent dependency violations, unvalidated input, raw tracebacks, truncating writes and broken setup. Its full record: `git show 4a6ff48:AUDIT_AND_PLAN.md`. Finding IDs continue from it.

## 1. Platform Intent and Definition of Good and Successful Completion

**Intent** (README.md, SPEC.md, PLAN.md, memory/constitution.md): a planner whose plans are "explainable, auditable, and human-controlled". SPEC.md and PLAN.md also call for persistent plan state, replanning and deltas, which are not built (F6).

**Implemented:** `tea plan --tasks <file.json> --out <dir>`. Flow: `cli.main` -> `loader.load_tasks` -> `planner.sequence_tasks` -> `planner.write_plan` -> `state.json` + `plan.md`.

### a. Core outcome

- Every input task appears exactly once in `state.json` and in `plan.md`; task text adds no line to `plan.md` (inline Markdown or HTML is not escaped, F25).
- No task precedes a prerequisite unless that is impossible, and then the output says so.
- Exit code 0 with `state.json` and `plan.md` written.

### b. Reliability and failure semantics

- Bad input or unwritable output: exit 1, one plain line, nothing written.
- A failed write leaves the previous files intact.
- Same input gives the same order. No network, retries or timeouts are involved.

### c. Data and boundary guarantees

- Input is validated at load. Nothing is silently reinterpreted or dropped.
- The tool never destroys its own input.
- UTF-8 regardless of locale.

### d. Operational verification

- `pytest`, `ruff check` and `mypy src` pass; the README quickstart and `make venv install test run` work on a fresh clone.

## 2. Baseline Health (commit `4a6ff48`)

| Check | Result |
|---|---|
| `python3 -m pytest -q` (3.12.8) | 59 passed |
| Same on a fresh copy, Python 3.11 and 3.10 | 59 passed on each |
| `ruff check src tests` | All checks passed |
| `mypy src` | no issues in 5 source files |
| `ruff format --check src tests` | 3 files would be reformatted |
| Fresh clone: README quickstart, `make venv install test run` | all pass |

## 3. Prioritized Findings

Line numbers refer to commit `4a6ff48`.

| ID | Severity | Status | Category | Location | Gap / Failure Mode | Proposed Fix | Verification Method |
|---|---|---|---|---|---|---|---|
| F8 | P1 (was P2) | COMPLETED | Silent failure | `src/tea/loader.py:50-55` | Unknown keys are dropped. `depends_on` ordered `deploy` before `build`, exit 0, no warning. `Title`/`Due_Date` lose all content. Same failure class as F1, so re-graded. | Warn for each unknown field on stderr, in `state.json` and `plan.md`; keep exit 0. | `pytest tests/test_contract.py` (F8 cases, red then green) |
| F17 | P1 | COMPLETED | Data loss | `src/tea/cli.py:27-28`; `src/tea/planner.py:159`, `:177-178` | When the input is `<out>/state.json` or `<out>/plan.md` (directly or by link), it is overwritten with the output. Exit 0, original gone. | Refuse before writing. | `pytest tests/test_contract.py` (F17 cases, red then green) |
| F9 | P1 (was P2) | COMPLETED | Output integrity | `src/tea/planner.py:169`, `:171` | A newline in a title, id or dependency adds forged entries and a fake Warnings section to `plan.md`, breaking criterion a. | Replace control characters with a space when rendering `plan.md`. | `pytest tests/test_contract.py` (F9 cases, red then green) |
| F6 | P1 | OPEN DECISION | Intent gap | `src/tea/planner.py:147-179` | Replanning, deltas and history do not exist. `state.json` is overwritten each run and never read. README now says so. | OD-1 | n/a |
| F7 | P1 | OPEN DECISION | Scheduling policy | `src/tea/planner.py:14-17`, `:96-104` | Undated tasks go first and blockers do not inherit urgency. README now documents this as the behavior. | OD-2 | n/a |
| F11 | P2 | DEFERRED | CI blind spot | `.github/workflows/ci.yml:14-20` | CI runs only `pytest`, only on 3.11, although `requires-python` is `>=3.10`. Criterion d is not enforced. | Add `ruff check`, `mypy src` and a version matrix. | CI run |
| F10 | P2 | DEFERRED | Performance | `src/tea/planner.py:96-104` | O(n^2) sequencing; about 2.4s for a 4000-task chain. | Kahn's algorithm with a heap. | Timing check |
| F19 | P2 | DEFERRED | Silent failure | `src/tea/loader.py:59` | A repeated JSON key keeps the last value: a second `"dependencies": []` erases the first without a signal. | Detect with `object_pairs_hook` and reject or warn. | Unit test |
| F18 | P3 | OPEN DECISION | Scheduling policy | `src/tea/planner.py:14-17` | A date-only deadline sorts before any time on the same day. | OD-6 | n/a |
| F12 | P3 | DEFERRED | Cosmetic | `src/tea/planner.py:171` | Double space before `(due ...)`. | Drop it. | Unit test |
| F13 | P3 | DEFERRED | Hygiene | `src/tea/*.py`; `tests/test_tea_cli.py:4-6` | `ruff format` drift; `sys.path` hack; unfilled `.specify/memory/constitution.md`. | Format once, clean up. | Checks |
| F14 | P3 | DEFERRED | Scheduling | `src/tea/planner.py:97-101` | A task with an unknown dependency waits until nothing else is ready. | Treat unknown dependencies as non-blocking. | Unit test |
| F15 | P3 | DEFERRED | Input | `src/tea/loader.py:59` | A UTF-8 byte order mark is rejected. | Read with `utf-8-sig`. | Unit test |
| F16 | P3 | DEFERRED | Scheduling | `src/tea/planner.py:58-75` | Forced order inside a cycle may break more edges than necessary (the minimum is NP-hard). | None without a real need. | n/a |
| F20 | P3 | DEFERRED | Failure semantics | `src/tea/cli.py:35-38` | Closing stdout early (`tea plan ... \| true`) prints a `BrokenPipeError` trace after the files are written. | Handle `BrokenPipeError`. | Subprocess test |
| F21 | P3 | DEFERRED | Auditability | `src/tea/planner.py:161` | `plan.md` carries no run id, so it cannot be matched to `state.json`. | Add the run id to `plan.md`. | Unit test |
| F22 | P3 | DEFERRED | Correctness | `src/tea/loader.py:98-103` | A dependency naming a not-yet-generated id binds to whichever task later receives it (needs an id collision), with no warning. | Resolve dependencies against explicit and position ids only. | Unit test |
| F23 | P3 | DEFERRED | Output | `src/tea/planner.py:125-148` | If both outputs link to one file, the run exits 0 and only one survives. | Refuse identical targets. | Unit test |
| F24 | P3 | DEFERRED | Ordering | `src/tea/planner.py:23-24` | `09:30:00` sorts after `09:30`, so equal times are not tied by title. | Normalise precision in the sort key. | Unit test |
| F25 | P3 | DEFERRED | Output | `src/tea/planner.py:184` | HTML in a title is written verbatim and a viewer may render extra list entries. | Escape `<` when rendering. | Unit test |
| F26 | P3 | DEFERRED | Data loss | `src/tea/cli.py:30-33` | On macOS, `--tasks /dev/stdin` redirected from an output file is not detected. | Compare the open input's inode. | Subprocess test |

## 4. Selected Single-Run Remediation Batch

In order: F8, F17, F9. Only three findings are genuine, fixable P1s. F6 and F7 are P1 but need a product decision, and no P2 was promoted to fill the batch.

An independent review of the batch found that the first F17 check compared the unresolved output path, so `--out newdir/..` or a link through a missing directory still destroyed the input. It now resolves paths as the writer does. It also found untested control characters, now covered.

## 5. Deferred Backlog and Open Product Questions

Deferred: F11, F10, F19, F12-F16, F20-F26.

- **OD-1: replanning and deltas (F6).** Define what a delta contains, where history lives and how completion is expressed.
- **OD-2: ordering policy (F7).** Recommendation: a task's effective due date is the earliest among its own and those of everything it blocks; tasks with none go last.
- **OD-3: should warnings fail the run?** Cycles and unknown dependencies exit 0, and unknown fields will too. A strict mode is a contract change.
- **OD-4: numeric UTC offsets** are rejected because ordering compares strings.
- **OD-6: date-only deadlines (F18).** Decide whether `2025-01-05` means start or end of that day. End of day would be the usual reading of a deadline.

## 6. Final Health vs Baseline

| Check | Baseline `4a6ff48` | Final |
| --- | --- | --- |
| Tests, Python 3.12.8 | 59 passed | 83 passed |
| Tests, fresh copy, Python 3.11 and 3.10 | 59 passed | 83 passed |
| `ruff check src tests` | pass | pass |
| `mypy src` | 0 errors | 0 errors |
| `ruff format --check` | 3 files | 3 files (same pre-existing three) |
| Fresh clone: quickstart, `make venv install test run` | pass | pass |

Local runs on macOS. CI on PR #3 ran at `2372b26` (Ubuntu 26.04, Python 3.11, `pytest -q` only): 83 passed. CI does not run `ruff` or `mypy` (F11).

## 7. Residual Risk

- Task files that carry extra metadata now produce warnings on every run.
- The overwrite check runs before the write; a link changed between the two is not caught.
- From the first pass, still true: the two outputs are replaced one at a time; a writable file in a read-only directory fails; custom extended attributes and hard links are not preserved; Windows is untested.
