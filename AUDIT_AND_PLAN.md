# Audit and Remediation Plan: Temporal Executive Agent

Fourth pass. Audit date: 2026-12-23. Baseline commit: `01da092` (`main`). The pass was merged in pull request #6; F38 and F40 were fixed after it.

Earlier passes, with their full records:

- First (PR #1, `git show 4a6ff48:AUDIT_AND_PLAN.md`): F1-F5, silent dependency violations, unvalidated input, tracebacks, truncating writes, broken setup.
- Second (PR #3, `git show 816e556:AUDIT_AND_PLAN.md`): F8, F17, F9, unknown fields dropped, input overwritten, forged plan lines.
- Third (PR #4, `git show 01da092:AUDIT_AND_PLAN.md`): F27, F28, F19, ids missing from `plan.md`, warnings naming the wrong task, repeated keys.

F49-F51 and the hook changes to F34, F36 and F42 came from a later audit and are marked below. F52-F61 were added by later single fixes (pull requests #12-#20). Sections 1 to 7 hold the current finding statuses; the health table in section 6 is from the fourth pass. Current baseline: [HANDOFF_STATE.md](HANDOFF_STATE.md).

Finding IDs continue from them. This pass covers `scripts/demo/`, merged after the third pass. No new finding in `src/tea/`.

## 1. Platform Intent and Definition of Good and Successful Completion

**Intent** (README.md, SPEC.md, PLAN.md, memory/constitution.md): a planner whose plans are "explainable, auditable, and human-controlled". SPEC.md and PLAN.md also call for persistent state, replanning and deltas, which are not built (F6).

**Implemented:** `tea plan --tasks <file.json> --out <dir>`. Flow: `cli.main` -> `loader.load_tasks` -> `planner.sequence_tasks` -> `planner.write_plan` -> `state.json` + `plan.md`. Beside it, `scripts/demo/run_demo_capture.py` records real runs into `docs/demo/`, and `scripts/demo/leak_scan.py` gates what gets published.

### a. Core outcome

- Every input task appears exactly once in `state.json` and `plan.md`; task text adds no line to `plan.md`.
- No task precedes a prerequisite unless that is impossible, and then the output says so.
- A reader of `plan.md` alone can tell which entry each dependency and warning refers to, for ids made of ordinary printable text (F29). A field warning lists up to ten tasks.
- The demo shows only output from real runs.

### b. Reliability and failure semantics

- Bad input or unwritable output: exit 1, one plain line, nothing written.
- A failed write leaves the previous files intact. Same input gives the same order.
- A capture that does not behave as scripted stops before `docs/demo/` is touched.

### c. Data and boundary guarantees

- Input is validated at load. Nothing is silently reinterpreted or dropped.
- The tool never overwrites its own input. UTF-8 regardless of locale.
- The leak gate never reports clean for content it claims to check and did not.
- Checking the repository never changes it.

### d. Operational verification

- `pytest`, `ruff check` and `mypy src` pass; the README quickstart and `make venv install test run` work on a fresh clone.
- `leak_scan.py --self-test` and `leak_scan.py` pass.

## 2. Baseline Health (commit `01da092`)

| Command | Result |
| --- | --- |
| `python3 -m pytest -q` (3.12.8) | 90 passed |
| Same, `git archive` copy, Python 3.11.13 | 90 passed |
| `ruff check src tests scripts` | All checks passed |
| `mypy src` | no issues in 5 source files |
| `ruff format --check src tests scripts` | 3 files would be reformatted (`cli.py`, `loader.py`, `planner.py`) |
| `mypy scripts/demo` (not a project check) | 3 errors |
| `leak_scan.py --self-test` | passed |
| `leak_scan.py` | 77 OCR frames, 0 findings |

## 3. Prioritized Findings

Line numbers refer to commit `01da092`. Each P0-P2 row was reproduced in a throwaway repository.

| ID | Severity | Status | Category | Location | Gap / Failure Mode | Proposed Fix | Verification Method |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F30 | P1 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py:212-218` | A merge commit shows no diff to `diff-tree`, so text typed into an unpushed merge or conflict resolution was never scanned. Gate reported clean. | `--remerge-diff`: scan what the merge itself changed. Octopus merges are compared with the first parent. | `pytest tests/test_leak_gate.py -k "merge or conflict or upstream"` |
| F31 | P1 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py:222` | With `color.ui` or `color.diff` set to `always`, added lines start with a color code, so staged and uncommitted text was skipped. Gate reported clean. | `--no-color`. | `pytest tests/test_leak_gate.py -k colored` |
| F32 | P1 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py:246-260`, `:289-318` | Pictures were read by OCR only at their current path under the publish set. A replaced screenshot in unpushed history, or a staged version, was only searched for bytes, so visible text passed. A push publishes it. | OCR each changed picture version that differs from the files on disk. | `pytest tests/test_leak_gate.py -k picture` |
| F33 | P1 | COMPLETED | Data damage | `scripts/demo/leak_scan.py:409-412` | With `GIT_DIR` set, as in a hook in a linked worktree, `--self-test` acted on the real repository: added a commit, set `user.name` to `Demo Person`, moved `origin/main`. | Drop git's repository variables for the self-test. | `pytest tests/test_leak_gate.py -k git_dir` |
| F6 | P1 | OPEN DECISION | Intent gap | `src/tea/planner.py` (`write_plan`) | Replanning, deltas and history do not exist. README says so. | OD-1 | n/a |
| F7 | P1 | OPEN DECISION | Scheduling policy | `src/tea/planner.py` (`_due_date_key`, `sequence_tasks`) | Undated tasks go first; blockers do not inherit urgency. README documents this. | OD-2 | n/a |
| F49 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`_changes`) | Nothing ran the gate on a push, and it read only the current branch, so another branch, a tag or a ref name was never checked. | A `pre-push` hook that scans what the push sends. | `pytest tests/test_pre_push.py` |
| F50 | P2 | COMPLETED | Command execution | `.specify/scripts/bash/` | Three unused scripts ran text from the branch name as shell. | Remove the unused Spec Kit scaffolding. | Files removed |
| F51 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`build_blocklist`) | A quoted `.env` value followed by a comment is never matched, and a `.env` below the top folder is not read. The hook had this too. | Take the text between the quotes; search subfolders, not installed packages. | `pytest tests/test_leak_gate.py tests/test_pre_push.py -k "env or quotes"` |
| F35 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`build_blocklist`, `_found`) | Identifiers and `.env` values shorter than 4 characters are dropped from the blocklist. | Match short names as whole words, short `.env` values next to their key. Matching a value such as `1` on its own would block nearly every push, and a user or host name such as `dev` still blocks that word anywhere. | `pytest tests/test_leak_gate.py -k "short or one_character or nothing_to_match or switch or byte_order"` |
| F52 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`_is_env_file`) | Env files named like `prod.env` are not read, so committing one, or one of its values, passes. | Read `*.env` too, except templates such as `example.env`. | `pytest tests/test_leak_gate.py tests/test_pre_push.py -k "dot_env or prod_env or projects_env"` |
| F53 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`_is_env_file`) | Env files named like `prod.env.local` or `prod.env.bak` are not read. | Read `*.env.*` and `*.env~` too, except templates, encrypted files, source and documentation. | `pytest tests/test_leak_gate.py tests/test_pre_push.py -k "dot_env or prod_env or env_in_its_name"` |
| F54 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`_is_env_file`) | Copies of env files named like `prod.env-backup`, `prod.env_old` or `prod.env copy` are not read. | Read any name where `.env` is followed by something other than a letter, with the same skips as F53. | `pytest tests/test_leak_gate.py tests/test_pre_push.py -k "dot_env or prod_env or env_in_its_name"` |
| F55 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`_COPY`) | Copies named with a word glued to `.env`, such as `prod.envbak` or `prod.envold`, are not read. | Read them when the word names a copy. Any other letters would also match `main.environment.md` or `proxy.envoy`. | `pytest tests/test_leak_gate.py tests/test_pre_push.py -k "dot_env or prod_env or env_in_its_name"` |
| F56 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`_COPY`) | Copies with no dot before `env`, such as `prod-env.bak` or `env.backup`, are not read. | Read them only when a backup word is the next ending, so `set-env.sh` and `env.py` stay unread. | `pytest tests/test_leak_gate.py tests/test_pre_push.py -k "dot_env or prod_env or env_in_its_name"` |
| F57 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`_COPY`, `_STAGE_WORDS`) | Env files named like `prod-env.local` or `env.production`, with no dot before `env`, are not read. | Read them when every ending, apart from a final backup word, says where an app runs. | `pytest tests/test_leak_gate.py tests/test_pre_push.py -k "dot_env or prod_env or env_in_its_name"` |
| F58 | P2 | COMPLETED | Correctness | `scripts/demo/leak_scan.py` (`self_test`) | `--self-test` crashes when one text is two identifiers, such as a git name equal to the login name, or a clone directly under the home folder: the blocklist keeps one label. | Check that the values are in the blocklist, not that every label survived. | `pytest tests/test_leak_gate.py -k the_self_test` |
| F59 | P2 | COMPLETED | Happy path | `scripts/demo/run_demo_capture.py` | The demo gives the test suite 300 seconds, which a busy Mac exceeds, so the capture fails. | Give the test step 1800 seconds; other steps keep 300. | Run `python scripts/demo/run_demo_capture.py`. |
| F60 | P2 | COMPLETED | Test gap | `tests/test_contract.py` | The documented title tie-break and the place of undated tasks can be removed with every test passing. | Add one test for each. | `pytest tests/test_contract.py -k "same_due_date or no_due_date"` |
| F61 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`_found`, `self_test`) | An upper-cased copy of a value with `µ` or `ß` is not found, and `--self-test` crashes on such a value. | Compare with `casefold()`; leave a dotless `ı` as written in the self-test. | `pytest tests/test_leak_gate.py -k "upper_case or upper_cased or such_a_git_name"` |
| F34 | P2 | DEFERRED (hook: COMPLETED) | Silent failure | `scripts/demo/leak_scan.py:208` | If the branch tracks a local branch, commits already on that branch are treated as pushed. | List commits not on any remote-tracking ref. | Unit test |
| F36 | P2 | DEFERRED (hook: COMPLETED) | Coverage | `scripts/demo/leak_scan.py:220-262` | Unpushed commit messages are not scanned. | Scan them for secrets, private IPs and home paths only; names and co-author addresses are expected there. | Unit test |
| F38 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`_changes`, `scan_changes`) | A file that changes type, such as a symlink replaced by a picture and later removed, is skipped. Gate reports clean. | `--diff-filter=AMT`; links and submodules skip the binary pass. | `pytest tests/test_leak_gate.py -k "symlink or submodule"` |
| F39 | P2 | DEFERRED | Silent failure | `scripts/demo/leak_scan.py` (`_changes`) | `--remerge-diff` reruns a custom merge driver, so text the driver generates shows no difference. The scan also runs the driver. | Disable configured drivers for the scan. | Unit test |
| F40 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (git calls) | With a `git replace` ref, the gate reads the replacement and a push sends the original. | `--no-replace-objects` on every git call. | `pytest tests/test_leak_gate.py -k replace_ref` |
| F41 | P2 | DEFERRED | Coverage | `scripts/demo/leak_scan.py` (`scan_changes`) | For LFS files only the pointer is scanned, while a push uploads the content. | Report an added pointer as unread. | Unit test |
| F44 | P2 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`scan_changes`) | A `diff` attribute makes git show a binary as text, so the binary and picture pass skips it. | Also check each changed file's bytes for NUL. | `pytest tests/test_leak_gate.py -k forced_to_text` |
| F10 | P2 | DEFERRED | Performance | `src/tea/planner.py` (`sequence_tasks`) | O(n^2). 5,000 independent tasks take 2.8s, 20,000 take 47s (measured in the third pass). | Kahn's algorithm with a heap. | Timing test |
| F11 | P2 | DEFERRED | CI blind spot | `.github/workflows/ci.yml:14-20` | Only `pytest`, only 3.11. | Add `ruff check`, `mypy src`, version matrix. | CI run |
| F37 | P3 | DEFERRED | Output | `scripts/demo/leak_scan.py:336` | A leak in a file name is echoed in the finding's location. | Mask it. | Unit test |
| F42 | P3 | COMPLETED | Coverage | `scripts/demo/leak_scan.py` (`scan_changes`) | The name of a readable binary file, added and later removed, is not scanned. | Scan changed file names. | Unit test |
| F43 | P3 | DEFERRED | False positive | `scripts/demo/leak_scan.py` (`_changes`) | A merge can report content already pushed on another branch or taken from upstream. It fails closed. | Skip content that is already pushed. | Unit test |
| F45 | P3 | COMPLETED | Silent failure | `scripts/demo/leak_scan.py` (`scan_changes`) | A staged binary named like `0:x.bin` is read as `x.bin`. It is caught once committed. | Read staged and committed files by blob id. | `pytest tests/test_leak_gate.py -k stage_number` |
| F46 | P3 | COMPLETED | Failure semantics | `scripts/demo/leak_scan.py` (`scan_changes`) | A staged binary that is missing on disk and hidden by `assume-unchanged` ends the scan with a traceback. It fails closed. | Read the stored blob unless the file on disk differs. | `pytest tests/test_leak_gate.py -k assume_unchanged` |
| F47 | P3 | DEFERRED | Coverage | `scripts/demo/leak_scan.py` (`scan_changes`) | Unreadable bytes with no NUL count as text, so a staged or unpushed version is not flagged as a binary the gate cannot read. | Treat bytes that are not UTF-8 as binary. This also flags Latin-1 text. | Unit test |
| F48 | P3 | DEFERRED | False positive | `scripts/demo/leak_scan.py` (`scan_changes`) | An unstaged file in a UTF-16 `working-tree-encoding`, or a staged text file with a NUL far into it, is reported as unreadable. It fails closed. | Accept, or decode by attribute. | Unit test |
| F12 | P3 | DEFERRED | Cosmetic | `src/tea/planner.py` (`write_plan`) | Double space before the details. | Drop it. | Unit test |
| F13 | P3 | DEFERRED | Hygiene | `src/tea/*.py`; `tests/test_tea_cli.py:4-6` | Format drift; `sys.path` hack. | Clean up. | Checks |
| F14 | P3 | DEFERRED | Scheduling | `src/tea/planner.py` (`sequence_tasks`) | A task with an unknown dependency waits until nothing else is ready. | Treat it as non-blocking. | Unit test |
| F15 | P3 | DEFERRED | Input | `src/tea/loader.py` (`load_tasks`) | A UTF-8 byte order mark is rejected, with a clear error. | `utf-8-sig`. | Unit test |
| F16 | P3 | DEFERRED | Scheduling | `src/tea/planner.py` (`_pick_when_stuck`) | Forced order in a cycle may break extra edges (minimum is NP-hard). | None without need. | n/a |
| F18 | P3 | OPEN DECISION | Scheduling policy | `src/tea/planner.py` (`_due_date_key`) | A date-only deadline sorts before any time that day. | OD-6 | n/a |
| F20 | P3 | DEFERRED | Failure semantics | `src/tea/cli.py:44-47` | Closing stdout early prints `BrokenPipeError` after the files are written. | Handle it. | Subprocess test |
| F21 | P3 | DEFERRED | Auditability | `src/tea/planner.py` (`write_plan`) | `plan.md` has no run id. | Add it. | Unit test |
| F22 | P3 | DEFERRED | Correctness | `src/tea/loader.py` (`load_tasks`) | A dependency on a not-yet-generated id can bind after an id collision. | Resolve against explicit and position ids only. | Unit test |
| F23 | P3 | DEFERRED | Output | `src/tea/planner.py` (`_replace_files`) | Both outputs linked to one file: only one survives. | Refuse. | Unit test |
| F24 | P3 | DEFERRED | Ordering | `src/tea/planner.py` (`_due_date_key`) | `09:30:00` sorts after `09:30`. | Normalise precision. | Unit test |
| F25 | P3 | DEFERRED | Output | `src/tea/planner.py` (`write_plan`) | HTML in a title is written verbatim. | Escape `<`. | Unit test |
| F26 | P3 | DEFERRED | Data loss | `src/tea/cli.py:34-39` | On macOS, `--tasks /dev/stdin` redirected from an output file is not detected. | Compare inodes. | Subprocess test |
| F29 | P3 | DEFERRED | Explainability | `src/tea/planner.py` (`_plan_id`); `src/tea/loader.py` (warnings) | Ids with control characters, backslashes or non-breaking spaces print differently in entries and warnings; ids `a`, `b` and `a, b` make `after a, b` ambiguous. | Render ids one way everywhere. | Unit test |

## 4. Selected Single-Run Remediation Batch

In order: F30, F31, F32, F33. All are in the leak gate, which was rewritten after its only review.

An independent review of the batch found one regression in the first F30 fix: comparing a merge with its first parent re-reported already pushed content after a `git pull --no-rebase`. It now uses `--remerge-diff`, and two tests cover it and a conflict resolution.

A second review of the merge scan found F38-F43 and no P1. All six were reproduced in throwaway repositories. This repository has no symlinks, replace refs, merge drivers or LFS files. F38 and F40 were fixed afterwards, with seven more tests (109 passed locally). A review of that fix found no P1 and nothing it broke, one leftover case of F38 (a link whose data holds NUL bytes, now fixed) and F44-F46. F44-F46 were fixed next, with ten more tests (119 passed locally). A review of that fix found no P1. It found one miss the fix had introduced (a link target left out of the diff under `core.bigFileThreshold`), now fixed, and F48.

## 5. Deferred Backlog and Open Product Questions

Deferred: F10-F16, F20-F26, F29, F34, F36, F37, F39, F41, F43, F47, F48. F34 and F36 remain only in a manual run.

- **OD-1: replanning and deltas (F6).** Define what a delta contains, where history lives and how completion is expressed.
- **OD-2: ordering policy (F7).** Recommendation: a task's effective due date is the earliest among its own and those of everything it blocks; tasks with none go last.
- **OD-3: should warnings fail the run?** All warnings exit 0. A strict mode is a contract change.
- **OD-4: numeric UTC offsets** are rejected because ordering compares strings.
- **OD-6: date-only deadlines (F18).** Start or end of that day?

## 6. Final Health vs Baseline

Fourth-pass numbers. The suite has grown since; see [HANDOFF_STATE.md](HANDOFF_STATE.md).

| Command | Baseline `01da092` | Final |
| --- | --- | --- |
| `python3 -m pytest -q` (3.12.8) | 90 passed | 102 passed |
| Same, fresh copy, Python 3.11.13 | 90 passed | 102 passed, with git and no ffmpeg or tesseract on `PATH` |
| New tests on the original commit | n/a | 10 failed, 2 passed (the two false-positive guards) |
| `ruff check src tests scripts` | pass | pass |
| `mypy src` | 0 errors | 0 errors |
| `ruff format --check src tests scripts` | 3 files | 3 files (same pre-existing three) |
| `mypy scripts/demo` | 3 errors | 3 errors (same) |
| `leak_scan.py --self-test`, `leak_scan.py` | pass, 0 findings | pass, 0 findings |
| `run_demo_capture.py` | not run | completed; `docs/demo/` recaptured from the final code |

These are local runs on macOS. CI (Linux, Python 3.11) on pull request #6 at `2bce91e`: 102 passed.

## 7. Residual Risk

- With F39, F41 and F47 open, a clean hook result does not prove that a push is free of leaks. A manual run also has F34, F36 and F49.
- A `.env` value of 2 or 3 characters is found only next to its key on one line, in the usual assignment and fallback forms. A value of 1 character, a switch such as `on` or `no`, a short value in picture or video metadata, and a short path or folder name above the repository are not looked for.
- Every `*.env` file and copy of one, apart from templates, encrypted files, source, documentation and web pages or drawings, is taken to hold secrets, including one committed on purpose, so a plain value in it blocks pushes that contain that word. Not read: a secrets file named like one of those, such as `prod.env.py` or a plain-text `prod.env.enc`; copies with any other word glued to `.env`, such as `prod.envlocal`; names with no dot before `env` unless the next ending is a backup word, or every ending says where an app runs, so `prod-env-backup`, `prod-env.eu` and `set-env.dev.sh` are not read; and values written as `KEY: value`.
- Matching uses `casefold()`, so `ß` also matches `ss`. An upper-cased copy of a value with a dotless `ı` is not found. The byte search in binary files uses `lower()`, so a value with an accented capital is not found inside a `.jpg`.
- A user or host name of 2 or 3 characters is matched as a whole word, so one that is also a code word (`dev`, `app`, `pi`) blocks ordinary text, and the only override is `git push --no-verify`.
- The hook is local to a clone where it was installed, and `git push --no-verify` skips it. Nothing on the server or in CI repeats the check.
- The gate now needs `git` 2.36 or newer when there is an unpushed merge; an older one reports "nothing scanned".
- After a merge, what a conflict resolution keeps from either side is not reported again. Those lines are covered by the side's own commit, or were already pushed.
- GIFs and videos are sampled at one frame per second, so text shown more briefly can be missed. OCR and pattern matching can miss things.
- From earlier passes: each `plan.md` entry carries its id; the two outputs are replaced one at a time; a writable file in a read-only directory fails; custom extended attributes and hard links are not preserved; Windows is untested.
