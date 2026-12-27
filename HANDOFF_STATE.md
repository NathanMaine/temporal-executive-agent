# HANDOFF_STATE

Read this first, then [README.md](README.md). Nothing is half-built.

## 1. Snapshot Metadata

- **Timestamp (UTC) & Branch:** 2026-12-27T17:11:00Z, `main`.
- **HEAD Commit SHA & Summary:** code baseline is `cab0c7e281e523a5523f282e3691d6b9f617e07d`, merge of pull request #20 (leak gate compares with `casefold`). The commit that adds this file sits on top of it and changes documentation only.
- **Working Tree Status:** Clean once that commit is made. The owner asked for it to be committed and pushed straight to `main`, without a pull request.

No stashes, open pull requests or open issues. Local and remote branch `audit/casefold` (`34912ad`) is merged and not yet deleted.

## 2. Executive State (Where We Left Off)

### Completed & Verified

- **Planner** (`src/tea/cli.py`, `loader.py`, `planner.py`): `tea plan` works. Unchanged since commit `01da092`. Tests: `tests/test_contract.py` (91), `tests/test_tea_cli.py` (1).
- **Leak gate** (`scripts/demo/leak_scan.py`): env file name rules (F51-F57), short values (F35), `casefold` matching (F61), self-test by value (F58). Tests: `tests/test_leak_gate.py` (266).
- **pre-push hook** (F49): installed in this clone at `.git/hooks/pre-push`. Tests: `tests/test_pre_push.py` (47).
- **Demo capture** (`scripts/demo/run_demo_capture.py`): test step timeout is 1800 s (F59). Not re-run in this pause.
- **Ordering tests** (F60): title tie-break and undated-first are covered.

All tests above: `python3 -m pytest -q`, 405 passed.

### In-Flight / Paused Mid-Stream

None. No function is half-written or stubbed. `git grep -nE "TODO|FIXME|NotImplemented" -- src tests scripts` returns nothing.

Unbuilt, not in progress: replanning, plan deltas, run history, query commands, `Task`/`PlanState` types (see [PLAN.md](PLAN.md)).

## 3. Environment & Verification Baseline

### Bootstrap

```bash
make install                 # .venv with the package and pytest
source .venv/bin/activate
# only for the leak gate and demo capture:
#   git >= 2.36, tesseract, ffmpeg on PATH
pip install -r scripts/demo/requirements.txt && python -m playwright install chromium
```

The working tree has no `.venv`, and system `python3` has no `tea` installed. Tests still run there because `tests/test_contract.py` and `tests/test_tea_cli.py` append `src/` to `sys.path`. To run the CLI without a venv: `PYTHONPATH=src python3 -m tea plan --tasks tasks/sample.json --out out`.

### Versions used

Python 3.12.8 (3.13.7 present, 3.10 and 3.11 absent), pytest 9.0.2, ruff 0.15.2, mypy 1.20.1, git 2.55.0, gh 2.85.0, tesseract 5.5.4, ffmpeg 8.0.1, playwright 1.57.0, Pillow 12.1.1, macOS.

### Results

Run on `cab0c7e` before the documentation edits.

| Command | Result |
| --- | --- |
| `python3 -m pytest -q -p no:cacheprovider` | `405 passed in 245.27s`, exit 0 |
| `ruff check .` | `All checks passed!` |
| `mypy src` | `Success: no issues found in 5 source files` |
| `ruff format --check src tests scripts` | exit 1: `5 files would be reformatted` (`leak_scan.py`, `cli.py`, `loader.py`, `planner.py`, `test_pre_push.py`). Not enforced. |
| `mypy scripts/demo` | `Found 3 errors in 2 files`: `import-not-found` `leak_scan.py:156`, `assignment` `leak_scan.py:839`, `list-item` `run_demo_capture.py:302`. Not enforced. |
| `python3 scripts/demo/leak_scan.py --self-test` | `self-test passed: 20 planted patterns, 10 local identifiers, binary files, 6 git and file cases, missing tools` |
| `python3 scripts/demo/leak_scan.py` | `scanned 21 files, ... 77 OCR frames: 0 findings` |
| CI on `main` at `cab0c7e` | success (ubuntu, Python 3.11, `pytest -q`) |
| `make test` on a fresh clone | `405 passed, 96 warnings in 266.19s`, exit 0 |
| `make run`, README quickstart, on the same clone | both exit 0; sample order `task-2`, `task-1`, `task-3`; a duplicate id exits 1 and writes nothing |

pytest may print `PytestWarning: (rm_rf)` about an old `garbage-*` folder in the system temp directory. No file in this repo creates it.

### Env vars and services

- Required env vars: none. No `.env`, ports, database or model endpoint.
- The gate reads `USER`/`USERNAME` and `git config user.name`/`user.email`.
- Network: `make install` downloads from the package index; `git push` and `gh` reach GitHub. `tea` itself is offline.

## 4. Known Blockers, Risks & Traps

No blockers. No failing tests.

### Risks (open findings, details in [AUDIT_AND_PLAN.md](AUDIT_AND_PLAN.md))

- F39: a custom merge driver can hide text from the gate, and the scan runs the driver.
- F41: only the LFS pointer is scanned.
- F34, F36: fixed in the hook only; a manual run still has them.
- F11: CI runs neither lint nor types, and only Python 3.11. The CI run also annotates a Node.js 20 deprecation for `actions/checkout@v4` and `actions/setup-python@v5`.
- Gate gaps: upper-cased copy of a value with a dotless `ı`; accented capital inside a `.jpg`; env names such as `prod.envlocal`, `prod-env-backup`, `prod-env.eu`; `KEY: value` lines.

### Do Not Touch / Watch Out For

- **Never commit to `main`, push, open or merge a pull request, or delete a branch without the owner asking for that action.** Earlier approval does not carry over.
- **The gate flags the `origin` URL and the owner's handle** (they contain a local identifier). Keep both out of `README.md`, `docs/`, `scripts/demo/`, commits and untracked files. Write `origin`.
- The gate reads every untracked file. A stray file can fail it. Run it after adding one.
- The hook runs the checked-out `leak_scan.py`. Do not push with unreviewed code checked out. Do not use `--no-verify`.
- Planted leaks in tests are assembled from parts (`"/Users/" + "somebody"`). Writing them whole trips the gate.
- `_COPY`, `_STAGE_WORDS`, `_TEMPLATES`, `_NOT_COPIES` in `leak_scan.py`: each branch is deliberate and tested, including what it must not read.
- `_found` uses `casefold()`; `.env` setting keys keep their case; `scan_bytes` uses `lower()`.
- `self_test` checks identifiers against its own limits (4 and 2), not `_long_enough`, so a fault there cannot excuse itself.
- `planner.py`: due dates compare as strings, so numeric UTC offsets are rejected on purpose. `_one_line` and `_plan_id` stop task text forging plan entries. `_replace_files` writes through symlinks and writes devices directly.
- Undated-first and no inherited urgency are documented behavior. Changing them is the owner's decision (F7).
- Do not run `ruff format` across the repo as a side effect.
- `run_demo_capture.py` overwrites `docs/demo/`, including large binaries.
- The full suite takes minutes on macOS (245 s at load average 16). CI takes seconds. It is not hung.
- Processes or temp folders prefixed `platform-demo-` may belong to another session. Leave them.
- Outside the repo, untracked: `../FORENSIC_AUDIT_2026-12-24.md` (read-only audit, status line current through #20) and `../_pipeline_tracker/` (its server was listening on `127.0.0.1:53247`; not needed; do not stop it unless asked).

## 5. Ordered Next Actions (Resume Queue)

### P0

- [ ] **Task #1: CI enforces lint, types and Python 3.10 to 3.13 (F11).**
  - **Goal:** every push runs `ruff check .`, `mypy src` and `pytest -q` on Python 3.10, 3.11, 3.12 and 3.13.
  - **Before starting:** work on a branch `audit/ci-matrix`.
  - **Files to Edit:** `.github/workflows/ci.yml` (matrix with `fail-fast: false`; install `ruff==0.15.2 mypy==1.20.1` in the workflow step, not in `pyproject.toml`). Then `README.md` (Status "CI" row, Quickstart Python sentence, Development "CI runs `pytest` only"), `AUDIT_AND_PLAN.md` (F11 row), this file.
  - **Acceptance Criteria / Verification Command:** locally `ruff check . && mypy src && python3 -m pytest -q` exits 0. After the owner approves a push and pull request, `gh pr checks <number>` shows four passing jobs.
  - **If 3.10 fails:** report it. Fixing the code or raising `requires-python` is the owner's choice.

### P1

- [ ] F39: stop configured merge drivers running during the scan. `scripts/demo/leak_scan.py` (`_changes`, `_commit_diff`), test in `tests/test_leak_gate.py`.
- [ ] F41: report an added LFS pointer as unread. `scan_changes`.
- [ ] Move `actions/checkout` and `actions/setup-python` off Node.js 20 (check their current releases).
- [ ] Owner approval needed: delete merged branch `audit/casefold`, local and on `origin`.

### P2

- [ ] Owner decisions: replanning (F6, OD-1), ordering policy (F7, OD-2), strict mode (OD-3), UTC offsets (OD-4), date-only deadlines (F18, OD-6).
- [ ] Recapture demo media: `python scripts/demo/run_demo_capture.py`, then `python3 scripts/demo/leak_scan.py` reports 0 findings and screenshot 07 shows the current test count. Update the README media notes.
- [ ] Gate: F34, F36 in manual runs; F37, F43, F47, F48; accented capitals in binaries.
- [ ] Planner: F10 (ordering is O(n^2)) and the P3 rows F12-F29 still marked DEFERRED.

## 6. Cold-Start Prompt for the Next Agent

```text
You are resuming paused work in this repository. Do not rely on earlier conversations.

1. Read HANDOFF_STATE.md and README.md in full.
2. Verify the baseline and report any difference from HANDOFF_STATE.md sections 1 and 3:
   git status --short --branch
   git log -n 5 --oneline
   python3 -m pytest -q
   ruff check .
   mypy src
3. Start Task #1 in section 5 immediately: make CI run ruff, mypy src and pytest on Python
   3.10 to 3.13.

Rules: do not commit to main, push, open or merge a pull request, or delete a branch unless I
ask for that action. Read "Do Not Touch / Watch Out For" before editing.
```
