# Audit and Remediation Plan: Temporal Executive Agent

Audit date: 2026-12-23. Baseline commit: `42c9272`. Work branch: `audit/remediation` (local, not pushed).

## 1. Platform Intent and Definition of Good and Successful Completion

**Stated intent** (README.md, SPEC.md, PLAN.md, memory/constitution.md): a research agent for long-horizon planning that tracks tasks, dependencies, deadlines and plan deltas over time, maintains persistent plan state, and produces plans that are "explainable, auditable, and human-controlled".

**What is implemented:** one command, `tea plan --tasks <file.json> --out <dir>`. Flow: `cli.main` -> `loader.load_tasks` -> `planner.sequence_tasks` -> `planner.write_plan` -> `state.json` + `plan.md`. No replanning, deltas, history or query path exists (see OD-1).

A successful run satisfies all of the following.

### a. Core outcome
- Input: a JSON array of task objects (`id`, `title`, `due_date`, `dependencies`; all optional).
- Every input task appears in the output exactly once.
- No task is listed before a prerequisite, unless that is impossible. When it is impossible (cycle, unknown dependency), the plan says so.
- Among tasks that are ready, earlier due dates come first.
- Output: `state.json` (run id, timestamp, ordered tasks, warnings) and `plan.md`; exit code 0.

### b. Reliability and failure semantics
- Bad input or unwritable output: non-zero exit, one plain-English line naming the problem, no traceback.
- Invalid input writes nothing.
- A failed or interrupted write never leaves a truncated `state.json` or `plan.md` where a good one existed.
- Same input gives the same task order.

### c. Data and boundary guarantees
- Types and date format are validated at the load boundary; nothing is silently reinterpreted.
- Task IDs are unique, because dependencies and any future delta are keyed on them.
- Text I/O is UTF-8 regardless of host locale.

### d. Operational verification
- The README quickstart works verbatim on a fresh clone.
- `make venv install test run` works and leaves `git status` clean.
- `pytest`, `ruff check` and `mypy src` pass.

## 2. Baseline Health (commit `42c9272`)

Toolchain: macOS, Python 3.12.8, pytest 9.0.2; ruff and mypy on PATH. CI pins Python 3.11 and runs `pytest -q` only.

| Check | Command | Result |
|---|---|---|
| Tests | `python3 -m pytest -q` | 1 passed |
| CI equivalent (3.11, fresh copy) | `pip install -e ".[dev]" && pytest -q` | 1 passed |
| Lint | `ruff check src tests` | All checks passed |
| Format | `ruff format --check src tests` | 3 files would be reformatted |
| Types | `mypy src` | 6 errors in `planner.py` |
| Make | `make venv`, `install`, `test`, `run` | all 4 fail: `No rule to make target` |
| README quickstart | verbatim, fresh venv | fails: `ModuleNotFoundError: No module named 'tea'` |

## 3. Prioritized Findings

Line numbers refer to baseline commit `42c9272`.

| ID | Severity | Status | Category | Location | Gap / Failure Mode | Proposed Fix | Verification |
|---|---|---|---|---|---|---|---|
| F1 | P0 | COMPLETED | Correctness, silent failure | `src/tea/planner.py:22-24`, `:28`; `src/tea/loader.py:15` | Cycles, self-dependencies and unknown dependencies exit 0 with a plan that violates prerequisites, with no signal. The fallback takes `remaining[0]`, which can be a task merely downstream of a cycle. Duplicate IDs satisfy a dependency early; auto-generated `task-N` can collide with an explicit ID. | Keep best-effort ordering, add warnings to stderr, `state.json` and `plan.md`; force-schedule only tasks that are truly stuck; reject duplicate explicit IDs; auto IDs skip taken values. | `pytest tests/test_contract.py` (8 F1 tests, red then green) |
| F2 | P1 | COMPLETED | Boundary validation | `src/tea/loader.py:13-19`; `src/tea/planner.py:11`, `:55` | `"dependencies": "a"` is iterated by character; non-ISO dates (`2025-1-5`, `next tuesday`) sort lexically and silently mis-order; `null` or int values crash with `TypeError`/`AttributeError`; `"title": null` renders as `None`. | Validate and normalize each task in the loader. | `pytest tests/test_contract.py` (F2 cases, red then green) |
| F3 | P1 | COMPLETED | Failure semantics | `src/tea/cli.py:25-31`; `src/tea/loader.py:9`; `src/tea/planner.py:45`, `:60` | Missing file, bad JSON and invalid input print tracebacks. Read and `plan.md` write use the locale encoding: a UTF-8 task file crashes under an ASCII locale. | `tea: error:` line with exit 1; explicit UTF-8. | `pytest tests/test_contract.py` (F3 cases, red then green) |
| F4 | P1 | SELECTED | Completion blocker | `Makefile:1-15`; `README.md:8-11` | Every Make target delegates to a parent Makefile that does not exist. Quickstart never installs the `src/` package, so it cannot import `tea`. No `.gitignore`, so venv and outputs show as untracked. | Self-contained Makefile, add install step to README, minimal `.gitignore`. | Fresh-copy script |
| F5 | P1 | COMPLETED | Persistence safety | `src/tea/planner.py:45`, `:60` | `write_text` truncates before writing. A full disk or kill mid-write destroys the only persisted plan state. | Write a sibling temp file, then `os.replace`. | `pytest tests/test_contract.py` (F5 cases; data-loss case red then green) |
| F6 | P1 | OPEN DECISION | Intent gap | `src/tea/planner.py:34-45`; `README.md:4,14` | Replanning, deltas and history do not exist. `state.json` is overwritten every run and never read. README says the agent "Tracks ... plan deltas over time". | OD-1 | n/a |
| F7 | P1 | OPEN DECISION | Scheduling policy | `src/tea/planner.py:10-12` | Undated tasks sort ahead of dated ones, and a blocker does not inherit the urgency of what it blocks: probe gave `c, a, b` where `b` is due first. | OD-2 | n/a |
| F8 | P2 | DEFERRED | Silent data loss | `src/tea/loader.py:14-19` | Unknown keys are dropped. A typo such as `depends_on` silently loses the dependency. | Warn on unknown keys. | Unit test |
| F9 | P2 | DEFERRED | Auditability | `src/tea/planner.py:57` | A newline in `title` forges extra lines in `plan.md`. | Collapse whitespace at render or reject. | Unit test |
| F10 | P2 | DEFERRED | Performance | `src/tea/planner.py:20-29` | O(n^2) sequencing. Reverse chain: 0.13s at 1k, 0.57s at 2k, 2.21s at 4k tasks. | Kahn's algorithm with a heap. | Timing check |
| F11 | P2 | DEFERRED | CI blind spot | `.github/workflows/ci.yml:15-20` | CI runs no lint or type check, so the 6 mypy errors went unnoticed. | Add `ruff check` and `mypy src` steps. | CI run |
| F12 | P3 | DEFERRED | Cosmetic | `src/tea/planner.py:57` | Double space before `(due ...)` in `plan.md`. | Drop the extra space. | Unit test |
| F13 | P3 | DEFERRED | Hygiene | `src/tea/*.py`; `tests/test_tea_cli.py:4-6`; `.specify/memory/constitution.md` | `ruff format` drift; `sys.path` hack in tests; unfilled constitution template duplicates `memory/constitution.md`. | Format once, remove hack, delete or fill template. | Checks |

The single existing test (`tests/test_tea_cli.py:11-21`) asserts only that the two files exist. It checks no ordering or failure behavior; the new tests close that gap for F1-F3 and F5.

## 4. Single-Run Remediation Batch

In order: F1, F2, F3, F5, F4. The `mypy` errors (`any` used as a type, `planner.py:10-34`) sit on lines F1 rewrites and are fixed with it.

## 5. Deferred Backlog and Open Product Questions

Deferred: F8, F9, F10, F11, F12, F13.

- **OD-1: replanning and deltas (F6).** Needs a product definition: what a delta contains, where history lives, and how completed tasks are expressed. Until then, README lines 4 and 14 describe more than the code does.
- **OD-2: ordering policy (F7).** Recommendation: effective due date = the earlier of a task's own date and the effective dates of everything it blocks; tasks with no effective date go last. Moving undated tasks last *without* inheritance would make things worse, because undated blockers of urgent work would sink. Not changed here because the repo does not say where undated tasks belong.
- **OD-3: should warnings fail the run?** F1 keeps exit 0 for cycles and unknown dependencies, preserving the deliberate best-effort fallback in the original code. A strict mode or non-zero exit is a contract change.
- **OD-4: timezone-aware due dates.** F2 accepts `YYYY-MM-DD` and naive `YYYY-MM-DDTHH:MM[:SS]`. Offsets are rejected because ordering compares strings, and mixed offsets would mis-order.
