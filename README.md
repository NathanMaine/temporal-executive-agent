# Temporal Executive Agent

A command-line planner that orders a list of tasks by their dependencies and due dates.
Give it a JSON task file. A successful run exits 0 and writes `plan.md` for people and
`state.json` for programs, and it warns about each dependency the order could not honor and
each field it ignored. It runs locally on the Python standard library, with no model or network
calls.

![Platform End-to-End Demo](docs/demo/gifs/01-hero-walkthrough.gif)

[Full-resolution video (MP4, 28 seconds)](docs/demo/videos/01-hero-walkthrough.mp4). The
commands in it are real runs on synthetic data.

## What's new

Reliability and validation fixes from the recent hardening passes:

- Dependency cycles and unknown dependencies are reported instead of passing as a normal plan.
- Duplicate ids, malformed due dates and wrong field types are rejected with a one-line error.
- Unknown fields such as `depends_on`, and keys repeated within a task, are named in warnings.
- `plan.md` shows each task id, so warnings and "after" notes can be matched to entries.
- A run whose task file is also an output file is refused, so the input is not overwritten.
- Line breaks and control characters in task text cannot add fake entries to `plan.md`.
- Both output files are staged before either is replaced, so a failure while staging leaves the
  previous files in place. The two replacements happen one at a time.
- `make test` and `make run` work from a fresh clone.

The leak gate can now run as a git `pre-push` hook, which checks what each push sends. The
unused Spec Kit templates and scripts were removed.

Fixes to the demo's leak gate (`scripts/demo/leak_scan.py`):

- Text typed into an unpushed merge or conflict resolution is now scanned.
- Forced git colors no longer make staged or uncommitted changes look empty.
- Replaced and staged versions of a picture are now read with OCR.
- `--self-test` run from a git hook no longer touches the real repository.
- Env files are read under many more names, such as `prod.env.local` and `prod.env-backup`.
- Values of two or three characters are matched next to their key.
- `µ` and `ß` are matched regardless of case.
- `--self-test` no longer fails when two identifiers are the same text.

## Status

| Surface | State |
| --- | --- |
| `tea plan` | Works |
| Replanning, plan deltas, run history, querying | [NOT BUILT], see [PLAN.md](PLAN.md) |
| Leak gate | [PARTIAL]: open gaps are listed in [AUDIT_AND_PLAN.md](AUDIT_AND_PLAN.md) |
| CI | [PARTIAL]: `pytest` on Python 3.11 only |
| Demo media in `docs/demo/` | Recorded at commit `40660a0`, when the suite had 102 tests |

| Cycles and unknown dependencies | Input warnings and rejected runs |
| --- | --- |
| ![Dependency cycle demo](docs/demo/gifs/02-dependency-cycle.gif) | ![Input guardrails demo](docs/demo/gifs/03-input-guardrails.gif) |

## Architecture and lifecycle

### System

One local process. It reads one file, writes two, and calls nothing over the network.

```mermaid
flowchart LR
    subgraph ingress["Ingress"]
        user["You or a script"]
        input["Task file (JSON)"]
    end
    subgraph core["tea, one local process"]
        cli["cli.py: parse and report"]
        loader["loader.py: validate"]
        order["planner.py: order"]
        writer["planner.py: write"]
    end
    subgraph disk["Output directory"]
        state["state.json"]
        plan["plan.md"]
    end
    user -->|"tea plan"| cli
    cli --> loader
    input --> loader
    loader -->|"tasks and warnings"| cli
    cli --> order
    cli --> writer
    writer --> state
    writer --> plan
    cli -->|"messages and exit code"| user
```

| Part | What it does |
| --- | --- |
| [cli.py](src/tea/cli.py) | Parses `tea plan`, turns failures into one `tea: error:` line, and protects the input file. |
| [loader.py](src/tea/loader.py) | The input boundary. Validates types, dates and ids, assigns missing ids, collects warnings. |
| [planner.py](src/tea/planner.py) | Orders tasks, handles cycles (strongly connected components), writes both outputs. |

### One run

There are no retries. A run that fails on its input or output exits 1, and you run it again
after fixing the cause.

```mermaid
sequenceDiagram
    actor U as You
    participant C as cli.py
    participant L as loader.py
    participant P as planner.py
    participant F as Output directory
    U->>C: tea plan --tasks tasks.json --out out
    C->>L: load the task file
    alt Invalid input
        L-->>C: error
        C-->>U: tea error line, exit 1, no files written
    else Valid input
        L-->>C: normalized tasks and input warnings
        C->>P: order the tasks
        P-->>C: ordered tasks
        alt Task file is also an output file
            C-->>U: tea error line, exit 1, no files written
        else Safe to write
            C->>P: write the plan
            alt Writing fails
                P-->>C: error
                C-->>U: tea error line, exit 1
            else Writing succeeds
                P->>F: stage both files, then replace state.json and plan.md
                C-->>U: warnings on stderr, file paths on stdout, exit 0
            end
        end
    end
```

### One task

What happens to each task while the planner orders them:

```mermaid
stateDiagram-v2
    [*] --> Validating
    Validating --> Rejected: any task is invalid
    Validating --> Waiting: the whole file is valid
    Waiting --> Ready: all its dependencies are placed
    Waiting --> Forced: no task at all is ready
    Ready --> Placed: undated first, then earliest date, then title
    Forced --> Placed: picked from a cycle or blocked group
    Placed --> Flagged: a dependency was not honored
    Placed --> [*]
    Flagged --> [*]
    Rejected --> [*]
```

"Forced" only happens with a dependency cycle or an unknown dependency. "Flagged" tasks are
the ones named in the warnings. The only state kept after a run is what it wrote to the output
directory, and nothing is read back on the next run.

## Visual walkthrough

### 1. A task file goes in

The input is a JSON array of tasks. `tea plan` takes that file and an output directory.

![Command help beside the synthetic release task file](docs/demo/screenshots/01-overview.png)

### 2. Dependencies first, then due dates

A task goes after the tasks it depends on, unless a cycle makes that impossible. Among ready
tasks the earlier due date wins. A ready task with no due date goes first.

![A successful run and the resulting plan.md](docs/demo/screenshots/02-plan-a-release.png)

### 3. The same order, for programs

`state.json` holds a run id, a timestamp, the ordered tasks and the warnings. The id and
timestamp are replaced with fixed values in this picture.

![state.json for the release plan](docs/demo/screenshots/03-state-json.png)

### 4. Cycles and unknown dependencies

You still get a plan and exit code 0. Each dependency the order breaks is listed on stderr, in
`state.json` and in `plan.md`. A script that must fail on a broken dependency should check
`warnings` in `state.json`.

![Cycle and unknown-dependency warnings beside plan.md](docs/demo/screenshots/04-dependency-cycle.png)

### 5. Typos do not pass silently

`depends_on` is not a field, so that dependency is not applied and the warning says so. When a
key appears twice in one task, the last value is used and the key is named.

![Warnings for an unknown field and a repeated key](docs/demo/screenshots/05-input-warnings.png)

### 6. Rejected runs write nothing

Invalid input, and an `--out` that would overwrite the task file, exit 1 with one line that
says why. Neither writes a file.

![Three rejected runs with their error lines](docs/demo/screenshots/06-fails-closed.png)

### 7. Verification

The test suite runs inside the walkthrough, followed by the files the walkthrough wrote. The
test count in this picture is from the recording, not from the current suite.

![pytest result and the generated files](docs/demo/screenshots/07-verification.png)

## Quickstart

Requires Python 3.10 or newer. CI runs 3.11. Version 3.10 is not tested.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
python -m tea.cli plan --tasks tasks/sample.json --out out
```

`make test` and `make run` do the setup and run the tests or the sample plan. The install also
adds a `tea` command.

## Development

```bash
make test          # creates .venv, installs .[dev], runs pytest
ruff check .       # lint; ruff is not in the dev extra
mypy src           # type check; mypy is not in the dev extra
```

The leak gate's tests start git often, so the suite can take several minutes on macOS. They need
`git` but not `tesseract` or `ffmpeg`. CI runs `pytest` only. `ruff format` is not enforced.

## Configuration

`tea plan` takes `--tasks <file>` (required) and `--out <directory>` (default `out`). It reads
no configuration files or environment variables.

The demo scripts need no variables of their own. The leak gate reads `USER` or `USERNAME` to
learn the login name. The capture script passes only `PATH`, `SYSTEMROOT`, `TEMP`, `TMP` and
`TMPDIR` from your shell to the commands it records.

### Task file

A UTF-8 JSON array of objects. Every field is optional.

| Field | Format |
| --- | --- |
| `id` | Non-empty string or integer, unique. Generated as `task-N` if omitted. |
| `title` | String (numbers are converted). `Untitled task` if omitted. |
| `due_date` | `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM[:SS[.fff]][Z]`. A space may replace `T`. Numeric offsets such as `+02:00` are rejected. |
| `dependencies` | List of task ids that must come first. |

Other fields are ignored, and each one is named in a warning so that a typo such as
`depends_on` does not pass silently. A key repeated within a task keeps its last value and is
also warned.

Invalid input exits with code 1 and a `tea: error:` line. A dependency cycle or an unknown
dependency still produces a best-effort plan with exit code 0, and is listed as a warning on
stderr, in `state.json` and in `plan.md`.

### Output

- `out/plan.md`: the ordered task list. Each entry shows its id.
- `out/state.json`: run id, timestamp, ordered tasks and warnings.

Each run overwrites both files. A run whose task file is one of them is refused.

### Ordering

- A task comes after the tasks it depends on.
- Among tasks that are ready, the earlier due date goes first. Tasks with the same due date, or
  with none, are ordered by title. A space, a `T` or a trailing `Z` makes no difference, but
  `09:00` sorts before `09:00:00`.
- A ready task with no due date goes ahead of ready tasks that have one.
- A task does not take on the urgency of the tasks it blocks.

## Run the demo

The capture script rebuilds the screenshots, GIFs and video under `docs/demo/` from the
synthetic task files in `scripts/demo/fixtures/`. It works in a temporary directory, starts no
server and blocks network requests from the browser. It needs `ffmpeg` on `PATH` (or
`pip install imageio-ffmpeg`). It has been run on macOS only.

```bash
source .venv/bin/activate
pip install -r scripts/demo/requirements.txt
python -m playwright install chromium
python scripts/demo/run_demo_capture.py
```

The capture runs the whole test suite as one of its steps, and overwrites the files under
`docs/demo/`.

## Leak gate

Before publishing new captures, run the leak gate. It needs `git` 2.36 or newer, `tesseract` and
`ffmpeg`. It checks the README, `docs/`, `scripts/demo/`, untracked files that git does not
ignore, and staged, modified
and unpushed changes for your username, home path, hostname, git identity, the names of the
folders above the clone, `.env` values, common secret formats, private IP addresses and
non-example email addresses. It reads images, and one frame per second of each GIF and video,
with OCR. A file it cannot read counts as a finding. Pattern matching cannot catch every kind of
secret.

```mermaid
flowchart LR
    subgraph manual["Manual run"]
        tree["README.md, docs/, scripts/demo/, untracked files not ignored"]
        changes["Staged, modified and unpushed changes"]
    end
    subgraph hook["pre-push hook"]
        pushed["What this push adds"]
    end
    rules["Patterns, plus identifiers and env values held in memory"]
    scan["Match text, bytes and OCR output"]
    tree --> scan
    changes --> scan
    pushed --> scan
    rules --> scan
    scan -->|"nothing found"| passed["exit 0"]
    scan -->|"found or unreadable"| failed["exit 1, the hook stops the push"]
```

An identifier or env value of four characters or more is matched regardless of case, even inside
a longer word, so a repository URL or account name that contains your username is a finding.
`ß` and `ss` count as the same text. Two gaps: an
upper-cased copy of a value with a dotless `ı` is not found, and neither is a value with an
accented capital inside a `.jpg`.

It reads `.env*` and `*.env` files in every folder except installed packages, and copies of them,
such as `prod.env.local` or `prod.env-backup`: any name where `.env` is followed by something
other than a letter, or by a word for a copy such as `bak`, `old` or `orig`, as in `prod.envbak`.
Where there is no dot before `env`, it reads a name only if `env` stands on its own and one of
those words is the next ending, as in `prod-env.bak` or `env.backup`. It also reads one whose
endings all say where an app runs, such as `prod-env.local` or `env.development.local`. It skips
templates named like `example.env`, `app.sample.env` or `secrets.env.example`, and, below the top
folder, `.env.example`, `.env.sample`, `.env.template` and `.env.dist`. Among copies it also skips
other templates, such as `app.env.j2`, encrypted files, such as `prod.env.sops`, and names that
end like source code, documentation or a web page or drawing, such as `next.env.d.ts` or
`setup.env-vars.svg`. From each file it takes `KEY=value` lines, so a value written as
`KEY: value` is not read. An env file that you commit on purpose counts too, so a plain value in
it, such as `production`, blocks that word. A value of four characters or more counts wherever it
appears, so a plain one such as a port number can raise a false alarm. A `.env` value of two or
three characters counts only next to its name on one line, as in `PIN=482`, `PIN: "482"` or
`getenv("PIN", "482")`. Written another way, such as on its own or as `ENV PIN 482`, it is not
caught. Neither are `on`, `off`, `no`, `yes`, a short value in a template, one in the metadata of
a picture or video, or any value of one character. A user, host or git name of two or three
characters counts as a whole word, so a user called `dev` also blocks `npm run dev`.

```bash
python scripts/demo/leak_scan.py --self-test
python scripts/demo/leak_scan.py
```

To run the gate on every push, install it once in your clone:

```bash
python3 scripts/demo/leak_scan.py --install-hook
```

The hook asks the remote what it already holds, then reads only what the push would add: the
commits, their messages, changed file names, tag messages and branch or tag names. A finding
stops the push. It does not rely on remote-tracking refs, which can be stale. When it cannot
tell what the remote holds (an empty remote, unfetched commits there, or URL rewrite rules) it
reads more history, where the name in `LICENSE` counts as a finding. Run `git fetch` first.
Author and committer lines are not checked.
Commit and tag messages may name the author, so names and email addresses are not flagged
there. A tag on a file or tree stops the push because the gate cannot read it. The hook also
stops the push if the gate cannot run, for example on an old checkout that lacks it.
`git push --no-verify` skips the hook. It is not installed by cloning, it does not replace an
existing hook, and LFS content is not read. It runs the script in the checked-out tree, so do
not push while code you have not reviewed is checked out.

## Repository map

| Path | What it holds |
| --- | --- |
| [src/tea/](src/tea/) | The planner: `cli.py`, `loader.py`, `planner.py` |
| [tests/](tests/) | Planner tests (`test_contract.py`, `test_tea_cli.py`), gate tests (`test_leak_gate.py`, `test_pre_push.py`) |
| [scripts/demo/](scripts/demo/) | Leak gate, demo capture, synthetic fixtures, HTML harness |
| [docs/demo/](docs/demo/) | Recorded screenshots, GIFs and video |
| [tasks/sample.json](tasks/sample.json) | Sample input used by `make run` |
| [.github/workflows/ci.yml](.github/workflows/ci.yml) | CI |
| [AUDIT_AND_PLAN.md](AUDIT_AND_PLAN.md) | Findings, open decisions, residual risk |
| [HANDOFF_STATE.md](HANDOFF_STATE.md) | Where work stopped and what comes next |

## Limits and not implemented

- Ordering time grows roughly with the square of the task count, so very large files are slow.
- Deadlines are not inherited: a task that blocks an urgent one is not moved up for that reason.
- Due dates take no time zone beyond a trailing `Z`.
- Windows is not tested.
- Replanning, plan deltas, run history and querying are listed in [PLAN.md](PLAN.md) but not
  built. Tasks have no completion status.

## License

[MIT](LICENSE). See also the [disclaimer](DISCLAIMER.md).
