"""Completion-contract tests: see AUDIT_AND_PLAN.md section 1."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
sys.path.append(str(SRC_ROOT))

from tea.cli import main  # noqa: E402
from tea.loader import load_tasks  # noqa: E402


def _task(task_id, *deps, **extra):
    return {
        "id": task_id,
        "title": task_id.upper(),
        "dependencies": list(deps),
        **extra,
    }


def _write(tmp_path, payload):
    path = tmp_path / "tasks.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _plan(tmp_path, payload):
    out = tmp_path / "out"
    assert (
        main(["plan", "--tasks", str(_write(tmp_path, payload)), "--out", str(out)])
        == 0
    )
    state = json.loads((out / "state.json").read_text(encoding="utf-8"))
    return state, (out / "plan.md").read_text(encoding="utf-8")


def _ids(state):
    return [task["id"] for task in state["tasks"]]


# F1: dependency integrity is never violated silently


def test_clean_input_orders_by_dependencies_then_due_date_without_warnings(
    tmp_path, capsys
):
    state, plan = _plan(
        tmp_path,
        [
            _task("report", "outline", "data"),
            _task("outline", due_date="2025-01-05"),
            _task("data", due_date="2025-01-03"),
        ],
    )
    assert _ids(state) == ["data", "outline", "report"]
    assert state["warnings"] == []
    assert "Warnings" not in plan
    assert capsys.readouterr().err == ""


def test_ready_tasks_with_the_same_due_date_are_ordered_by_title(tmp_path):
    state, _ = _plan(
        tmp_path,
        [
            _task("first-in-file", title="Beta", due_date="2025-01-05"),
            _task("second-in-file", title="Alpha", due_date="2025-01-05"),
        ],
    )
    assert _ids(state) == ["second-in-file", "first-in-file"]


def test_a_ready_task_with_no_due_date_goes_ahead_of_dated_ones(tmp_path):
    state, _ = _plan(
        tmp_path, [_task("dated", due_date="2025-01-05"), _task("undated")]
    )
    assert _ids(state) == ["undated", "dated"]


def test_cycle_is_reported_in_state_plan_and_stderr(tmp_path, capsys):
    state, plan = _plan(tmp_path, [_task("a", "b"), _task("b", "a")])
    assert sorted(_ids(state)) == ["a", "b"]
    assert len(state["warnings"]) == 1
    assert "cycle" in state["warnings"][0]
    assert "## Warnings" in plan
    assert state["warnings"][0] in capsys.readouterr().err


def test_self_dependency_is_reported(tmp_path):
    state, _ = _plan(tmp_path, [_task("a", "a")])
    assert len(state["warnings"]) == 1


def test_task_downstream_of_a_cycle_waits_for_it(tmp_path):
    state, _ = _plan(tmp_path, [_task("c", "a"), _task("a", "b"), _task("b", "a")])
    assert _ids(state).index("c") > _ids(state).index("a")


def test_cycle_that_depends_on_another_cycle_waits_for_it(tmp_path):
    state, _ = _plan(
        tmp_path,
        [_task("c", "d", "a"), _task("d", "c"), _task("a", "b"), _task("b", "a")],
    )
    assert set(_ids(state)[:2]) == {"a", "b"}


def test_densely_cyclic_input_finishes_quickly(tmp_path):
    ids = [f"t{n}" for n in range(200)]
    payload = [_task(i, *[other for other in ids if other != i]) for i in ids]
    started = time.monotonic()
    state, _ = _plan(tmp_path, payload)
    assert time.monotonic() - started < 3
    assert len(_ids(state)) == 200


def test_unknown_dependency_is_reported_and_known_dependencies_still_hold(tmp_path):
    state, _ = _plan(tmp_path, [_task("b", "a"), _task("a", "nope")])
    assert _ids(state) == ["a", "b"]
    assert len(state["warnings"]) == 1
    assert "unknown task 'nope'" in state["warnings"][0]


def test_duplicate_ids_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="duplicate id 'a'"):
        load_tasks(_write(tmp_path, [_task("a"), _task("a")]))


def test_generated_id_does_not_collide_with_explicit_id(tmp_path):
    tasks = load_tasks(_write(tmp_path, [{"title": "no id"}, {"id": "task-1"}]))
    assert len({task["id"] for task in tasks}) == 2


# F2: the load boundary validates instead of reinterpreting


@pytest.mark.parametrize(
    "task, message",
    [
        ("just a string", "task 1: must be an object"),
        ({"dependencies": "ab"}, "task 1: dependencies must be a list"),
        ({"dependencies": [["a"]]}, "task 1: dependency"),
        ({"id": ["a"]}, "task 1: id"),
        ({"id": True}, "task 1: id"),
        ({"id": ""}, "task 1: id"),
        ({"title": ["x"]}, "task 1: title must be a string"),
        ({"due_date": "next tuesday"}, "task 1: due_date"),
        ({"due_date": "2025-1-5"}, "task 1: due_date"),
        ({"due_date": "2025-13-01"}, "task 1: due_date"),
        ({"due_date": "2025-01-05T09:30+02:00"}, "task 1: due_date"),
        ({"due_date": 20250101}, "task 1: due_date"),
    ],
)
def test_invalid_task_is_rejected_with_its_position_and_field(tmp_path, task, message):
    with pytest.raises(ValueError, match=message):
        load_tasks(_write(tmp_path, [task]))


def test_null_and_empty_optional_fields_get_defaults(tmp_path):
    tasks = load_tasks(
        _write(
            tmp_path,
            [{"id": None, "title": None, "due_date": "", "dependencies": None}],
        )
    )
    assert tasks == [
        {"id": "task-1", "title": "Untitled task", "due_date": None, "dependencies": []}
    ]


def test_integer_ids_work_end_to_end(tmp_path):
    state, plan = _plan(
        tmp_path,
        [{"id": 2, "title": "B", "dependencies": [1]}, {"id": 1, "title": "A"}],
    )
    assert _ids(state) == ["1", "2"]
    assert "after 1" in plan
    assert state["warnings"] == []


@pytest.mark.parametrize(
    "due",
    [
        "2025-01-05",
        "2025-01-05T09:30",
        "2025-01-05T09:30:15",
        "2025-01-05 09:30",
        "2025-01-05T09:30:15Z",
        "2025-01-05T09:30:15.000Z",
    ],
)
def test_iso_dates_and_datetimes_are_accepted(tmp_path, due):
    assert load_tasks(_write(tmp_path, [{"due_date": due}]))[0]["due_date"] == due


# F3: failures are one plain line, exit 1, and nothing is written


@pytest.mark.parametrize(
    "content",
    [None, b"[{]", b'{"a": 1}', b'[{"due_date": "soon"}]', b'[{"title": "\xff"}]'],
    ids=["missing-file", "bad-json", "not-a-list", "invalid-task", "not-utf8"],
)
def test_bad_input_reports_one_line_and_writes_nothing(tmp_path, capsys, content):
    tasks = tmp_path / "tasks.json"
    if content is not None:
        tasks.write_bytes(content)
    out = tmp_path / "out"

    assert main(["plan", "--tasks", str(tasks), "--out", str(out)]) == 1

    err = capsys.readouterr().err
    assert err.startswith("tea: error: ")
    assert len(err.strip().splitlines()) == 1
    assert "tasks.json" in err
    assert not out.exists()


def test_unwritable_output_reports_one_line(tmp_path, capsys):
    out = tmp_path / "out"
    out.write_text("a file, not a directory")

    assert (
        main(
            ["plan", "--tasks", str(_write(tmp_path, [_task("a")])), "--out", str(out)]
        )
        == 1
    )
    assert capsys.readouterr().err.startswith("tea: error: ")


def test_utf8_text_survives_an_ascii_locale(tmp_path):
    tasks = _write(tmp_path, [{"id": "a", "title": "Café ✓"}])
    out = tmp_path / "out"
    env = dict(
        os.environ,
        PYTHONPATH=str(SRC_ROOT),
        LC_ALL="C",
        LANG="C",
        PYTHONUTF8="0",
        PYTHONCOERCECLOCALE="0",
    )

    result = subprocess.run(
        [sys.executable, "-m", "tea", "plan", "--tasks", str(tasks), "--out", str(out)],
        capture_output=True,
        env=env,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert "Café ✓" in (out / "plan.md").read_text(encoding="utf-8")


# F5: a failed write never damages the last good plan


def _replan(tmp_path, payload):
    out = tmp_path / "out"
    return main(
        ["plan", "--tasks", str(_write(tmp_path, payload)), "--out", str(out)]
    ), out


def test_failed_write_keeps_previous_outputs_and_leaves_no_temp_files(tmp_path):
    _plan(tmp_path, [_task("a")])
    out = tmp_path / "out"
    before = {path.name: path.read_bytes() for path in out.iterdir()}

    # A lone surrogate is valid JSON but cannot be encoded into plan.md.
    tasks = tmp_path / "tasks.json"
    tasks.write_text('[{"id": "a", "title": "\\ud800"}]', encoding="utf-8")

    assert main(["plan", "--tasks", str(tasks), "--out", str(out)]) == 1
    assert {path.name: path.read_bytes() for path in out.iterdir()} == before


def test_rewrite_preserves_file_mode_and_symlinks(tmp_path):
    real = tmp_path / "real-state.json"
    real.write_text("{}", encoding="utf-8")
    real.chmod(0o640)
    out = tmp_path / "out"
    out.mkdir()
    (out / "state.json").symlink_to(real)

    code, _ = _replan(tmp_path, [_task("a")])

    assert code == 0
    assert (out / "state.json").is_symlink()
    assert json.loads(real.read_text(encoding="utf-8"))["tasks"][0]["id"] == "a"
    assert real.stat().st_mode & 0o777 == 0o640


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a non-root POSIX user",
)
def test_read_only_state_is_not_overwritten(tmp_path):
    _plan(tmp_path, [_task("a")])
    state = tmp_path / "out" / "state.json"
    state.chmod(0o400)
    before = state.read_bytes()

    code, _ = _replan(tmp_path, [_task("b")])

    assert code == 1
    assert state.read_bytes() == before


# Review follow-ups


def test_numeric_title_is_rendered_as_text(tmp_path):
    state, _ = _plan(tmp_path, [{"id": "a", "title": 2024}, {"id": "b", "title": "A"}])
    assert [task["title"] for task in state["tasks"]] == ["2024", "A"]


def test_space_and_t_separated_datetimes_order_by_time(tmp_path):
    state, _ = _plan(
        tmp_path,
        [
            _task("late", due_date="2025-01-05 23:00"),
            _task("early", due_date="2025-01-05T01:00"),
        ],
    )
    assert _ids(state) == ["early", "late"]


def test_id_collision_does_not_shift_other_generated_ids(tmp_path):
    tasks = load_tasks(
        _write(
            tmp_path,
            [
                {"title": "Design"},
                {"title": "Build"},
                {"id": "task-1"},
                {"title": "Ship"},
            ],
        )
    )
    assert [task["id"] for task in tasks] == ["task-5", "task-2", "task-1", "task-4"]


def test_breaking_a_cycle_picks_the_task_with_fewest_unmet_dependencies(tmp_path):
    state, _ = _plan(
        tmp_path,
        [
            _task("t0", "t1", due_date="2025-01-01"),
            _task("t2", "t0", "t1"),
            _task("t1", "t2", "t0", due_date="2025-01-02"),
        ],
    )
    assert _ids(state)[0] == "t0"
    assert len(state["warnings"]) == 2


def test_independent_cycles_are_ordered_by_due_date(tmp_path):
    state, _ = _plan(
        tmp_path,
        [
            _task("a", "b", due_date="2030-01-01"),
            _task("b", "a", due_date="2030-01-01"),
            _task("c", "d", due_date="2025-01-01"),
            _task("d", "c", due_date="2025-01-01"),
        ],
    )
    assert _ids(state) == ["c", "d", "a", "b"]


def test_upstream_cycle_goes_first_even_when_titles_sort_later(tmp_path):
    state, _ = _plan(
        tmp_path,
        [_task("c", "d", "y"), _task("d", "c"), _task("y", "z"), _task("z", "y")],
    )
    assert set(_ids(state)[:2]) == {"y", "z"}


def test_long_chain_over_many_cycles_finishes_quickly(tmp_path):
    levels, loops = 400, 100
    payload = [_task(f"n{i}", f"s{i}", f"n{i + 1}") for i in range(levels)]
    for i in range(levels):
        payload += [_task(f"s{i}", f"r{i}"), _task(f"r{i}", f"n{i + 1}")]
    payload.append(_task(f"n{levels}", *[f"c{j}" for j in range(loops)]))
    payload += [_task(f"c{j}", f"c{j}") for j in range(loops)]
    started = time.monotonic()
    state, _ = _plan(tmp_path, payload)
    assert time.monotonic() - started < 3
    assert len(_ids(state)) == len(payload)


def test_repeated_dependency_is_warned_once(tmp_path):
    state, _ = _plan(tmp_path, [_task("a", "x", "x", "x")])
    assert len(state["warnings"]) == 1


def test_newline_in_an_id_cannot_split_a_message(tmp_path, capsys):
    tasks = _write(tmp_path, [{"id": "a\nb"}, {"id": "a\nb"}])
    assert main(["plan", "--tasks", str(tasks), "--out", str(tmp_path / "out")]) == 1
    assert len(capsys.readouterr().err.strip().splitlines()) == 1

    state, _ = _plan(tmp_path, [_task("a", "no\nsuch")])
    assert "\n" not in state["warnings"][0]


def test_deeply_nested_json_reports_one_line(tmp_path, capsys):
    tasks = tmp_path / "tasks.json"
    tasks.write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8")
    assert main(["plan", "--tasks", str(tasks), "--out", str(tmp_path / "out")]) == 1
    assert capsys.readouterr().err.startswith("tea: error: ")


@pytest.mark.parametrize("call", ["fsync", "replace"])
def test_interrupted_write_keeps_previous_outputs(tmp_path, monkeypatch, call):
    _plan(tmp_path, [_task("a")])
    out = tmp_path / "out"
    before = {path.name: path.read_bytes() for path in out.iterdir()}
    real, calls = getattr(os, call), []

    def fail_first_state_swap_or_second_flush(*args):
        calls.append(args)
        if len(calls) == (2 if call == "fsync" else 1):
            raise OSError(28, "No space left on device")
        return real(*args)

    monkeypatch.setattr(os, call, fail_first_state_swap_or_second_flush)

    code, _ = _replan(tmp_path, [_task("b")])

    assert code == 1
    assert {path.name: path.read_bytes() for path in out.iterdir()} == before


@pytest.mark.skipif(not hasattr(os, "chown"), reason="POSIX only")
def test_new_content_is_never_more_readable_than_the_target(tmp_path, monkeypatch):
    _plan(tmp_path, [_task("a")])
    (tmp_path / "out" / "state.json").chmod(0o600)
    (tmp_path / "out" / "plan.md").chmod(0o600)
    real, modes = os.fsync, []

    def record_mode(fd):
        modes.append(os.fstat(fd).st_mode & 0o777)
        return real(fd)

    monkeypatch.setattr(os, "fsync", record_mode)

    code, _ = _replan(tmp_path, [_task("b")])

    assert code == 0
    assert modes == [0o600, 0o600]


@pytest.mark.skipif(not hasattr(os, "getgroups"), reason="POSIX only")
def test_rewrite_preserves_group(tmp_path):
    _plan(tmp_path, [_task("a")])
    state = tmp_path / "out" / "state.json"
    others = [group for group in os.getgroups() if group != state.stat().st_gid]
    if not others:
        pytest.skip("user belongs to a single group")
    try:
        os.chown(state, -1, others[0])
    except OSError:
        pytest.skip("cannot change group here")

    code, _ = _replan(tmp_path, [_task("b")])

    assert code == 0
    assert state.stat().st_gid == others[0]


@pytest.mark.skipif(not os.path.exists("/dev/null"), reason="needs /dev/null")
def test_output_linked_to_a_device_is_written_through(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "plan.md").symlink_to("/dev/null")

    code, _ = _replan(tmp_path, [_task("a")])

    assert code == 0
    assert (out / "plan.md").is_symlink()


def test_directory_in_place_of_plan_leaves_state_untouched(tmp_path):
    _plan(tmp_path, [_task("a")])
    out = tmp_path / "out"
    before = (out / "state.json").read_bytes()
    (out / "plan.md").unlink()
    (out / "plan.md").mkdir()

    code, _ = _replan(tmp_path, [_task("b")])

    assert code == 1
    assert (out / "state.json").read_bytes() == before


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_make_rejects_an_old_python_without_leaving_a_venv(tmp_path):
    old_python = tmp_path / "old-python"
    old_python.write_text("#!/bin/sh\nexit 1\n")  # fails the version probe
    old_python.chmod(0o755)
    venv = tmp_path / "venv"

    result = subprocess.run(
        [
            "make",
            "-C",
            str(PROJECT_ROOT),
            "venv",
            f"PYTHON={old_python}",
            f"VENV={venv}",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode != 0
    assert "Python 3.10 or newer is required" in result.stderr
    assert not venv.exists()


def test_a_more_urgent_cycle_goes_first_even_with_more_dependencies(tmp_path):
    urgent, later = "2025-01-01", "2030-01-01"
    state, _ = _plan(
        tmp_path,
        [
            _task("x", "y", due_date=later),
            _task("y", "x", due_date=later),
            _task("a", "b", "c", due_date=urgent),
            _task("b", "a", "c", due_date=urgent),
            _task("c", "a", "b", due_date=urgent),
        ],
    )
    assert _ids(state) == ["a", "b", "c", "x", "y"]


@pytest.mark.skipif(shutil.which("make") is None, reason="needs make")
def test_make_explains_an_existing_venv_built_with_an_old_python(tmp_path):
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    stale = venv / "bin" / "python"
    stale.write_text("#!/bin/sh\nexit 1\n")  # fails the version probe
    stale.chmod(0o755)

    result = subprocess.run(
        ["make", "-C", str(PROJECT_ROOT), "install", f"VENV={venv}"],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode != 0
    assert "Delete it and rerun" in result.stderr


# F8: fields the tool does not understand are never dropped silently


def test_misspelled_field_is_warned_in_state_plan_and_stderr(tmp_path, capsys):
    state, plan = _plan(
        tmp_path,
        [{"id": "deploy", "depends_on": ["build"]}, {"id": "build"}],
    )
    assert state["warnings"] == ["ignored unknown field 'depends_on' in task 'deploy'"]
    assert state["warnings"][0] in plan
    assert state["warnings"][0] in capsys.readouterr().err


def test_an_unknown_field_is_reported_once_with_its_spread(tmp_path):
    state, _ = _plan(
        tmp_path, [{"id": "a"}, {"id": "b", "priority": 1}, {"id": "c", "priority": 2}]
    )
    assert state["warnings"] == ["ignored unknown field 'priority' in tasks 'b', 'c'"]


def test_unknown_field_and_dependency_warnings_are_both_reported(tmp_path, capsys):
    state, _ = _plan(tmp_path, [_task("a", "nope", note="x")])
    assert len(state["warnings"]) == 2
    assert capsys.readouterr().err.count("tea: warning: ") == 2


# F17: the tool never overwrites its own input


@pytest.mark.parametrize("name", ["state.json", "plan.md"])
def test_input_inside_the_output_directory_is_not_overwritten(tmp_path, capsys, name):
    tasks = tmp_path / name
    tasks.write_text(json.dumps([_task("a")]), encoding="utf-8")
    before = tasks.read_bytes()

    assert main(["plan", "--tasks", str(tasks), "--out", str(tmp_path)]) == 1

    assert tasks.read_bytes() == before
    assert [path.name for path in tmp_path.iterdir()] == [name]
    err = capsys.readouterr().err
    assert err.startswith("tea: error: ")
    assert len(err.strip().splitlines()) == 1


def test_out_path_through_a_missing_directory_does_not_overwrite_input(tmp_path):
    tasks = tmp_path / "state.json"
    tasks.write_text(json.dumps([_task("a")]), encoding="utf-8")
    before = tasks.read_bytes()

    assert (
        main(["plan", "--tasks", str(tasks), "--out", str(tmp_path / "newdir" / "..")])
        == 1
    )

    assert tasks.read_bytes() == before


def test_output_link_through_a_missing_directory_does_not_overwrite_input(
    tmp_path, capsys
):
    tasks = _write(tmp_path, [_task("a")])
    before = tasks.read_bytes()
    out = tmp_path / "out"
    out.mkdir()
    (out / "plan.md").symlink_to("../nope/../tasks.json")

    assert main(["plan", "--tasks", str(tasks), "--out", str(out)]) == 1

    assert tasks.read_bytes() == before
    assert "is also an output file" in capsys.readouterr().err


def test_output_linked_to_the_input_is_not_overwritten(tmp_path):
    tasks = _write(tmp_path, [_task("a")])
    before = tasks.read_bytes()
    out = tmp_path / "out"
    out.mkdir()
    (out / "plan.md").symlink_to(tasks)

    assert main(["plan", "--tasks", str(tasks), "--out", str(out)]) == 1

    assert tasks.read_bytes() == before
    assert not (out / "state.json").exists()


# F9: task text cannot forge lines in plan.md

_BREAKS = [
    "\n",
    "\r",
    "\r\n",
    "\x0b",
    "\x0c",
    "\x1c",
    "\x1d",
    "\x1e",
    "\x1b",
    "\x00",
    "\t",
    "\x7f",
    "\x85",
    "\u2028",
    "\u2029",
]


@pytest.mark.parametrize("brk", _BREAKS, ids=[repr(b) for b in _BREAKS])
def test_control_characters_cannot_add_lines_to_the_plan(tmp_path, brk):
    title = f"Draft{brk}## Warnings"
    dependency = f"x{brk}9. forged"
    state, plan = _plan(
        tmp_path,
        [
            {"id": dependency, "title": "X"},
            {"id": "b", "title": title, "dependencies": [dependency]},
        ],
    )
    assert plan.splitlines() == [
        "# Plan",
        "",
        "1. X  (id x 9. forged)",
        "2. Draft ## Warnings  (id b; after x 9. forged)",
    ]
    assert state["tasks"][1]["title"] == title
    assert state["tasks"][0]["id"] == dependency


def test_unknown_field_name_cannot_add_lines_to_the_plan(tmp_path):
    state, plan = _plan(tmp_path, [{"id": "a", "title": "A", "x\u2028## Forged": 1}])
    assert (
        len(plan.splitlines()) == 7
    )  # heading, blank, task, blank, heading, blank, warning


# F27: plan.md alone identifies every task it refers to


def test_every_plan_entry_shows_its_id(tmp_path):
    _, plan = _plan(
        tmp_path,
        [
            {"title": "Draft", "due_date": "2025-01-05"},
            {"title": "Collect", "due_date": "2025-01-03"},
            {"title": "Report", "dependencies": ["task-1"]},
        ],
    )
    assert plan.splitlines()[2:] == [
        "1. Collect  (id task-2; due 2025-01-03)",
        "2. Draft  (id task-1; due 2025-01-05)",
        "3. Report  (id task-3; after task-1)",
    ]


# F28: a warning names the task by the id the plan shows


def test_unknown_field_warning_names_the_right_plan_entry(tmp_path):
    state, plan = _plan(
        tmp_path,
        [
            {"title": "Deploy", "depends_on": ["b"], "due_date": "2025-03-01"},
            {"id": "b", "title": "Build", "due_date": "2025-01-01"},
        ],
    )
    assert state["warnings"] == ["ignored unknown field 'depends_on' in task 'task-1'"]
    assert "2. Deploy  (id task-1; due 2025-03-01)" in plan.splitlines()


# F19: a repeated key never erases a value silently


def _plan_text(tmp_path, text):
    tasks = tmp_path / "tasks.json"
    tasks.write_text(text, encoding="utf-8")
    out = tmp_path / "out"
    assert main(["plan", "--tasks", str(tasks), "--out", str(out)]) == 0
    state = json.loads((out / "state.json").read_text(encoding="utf-8"))
    return state, (out / "plan.md").read_text(encoding="utf-8")


def test_repeated_key_is_warned_in_state_plan_and_stderr(tmp_path, capsys):
    state, plan = _plan_text(
        tmp_path,
        '[{"id": "deploy", "dependencies": ["build"], "dependencies": []}, {"id": "build"}]',
    )
    expected = (
        "repeated key 'dependencies' in task 'deploy'; only the last value was used"
    )
    assert state["warnings"] == [expected]
    assert expected in plan
    assert expected in capsys.readouterr().err


def test_repeated_key_inside_a_discarded_value_is_not_blamed_on_a_task(tmp_path):
    text = (
        '[{"id": "a", "note": {"k": 1, "k": 2}, "note": 0}, {"id": "b"}, {"id": "c"}]'
    )
    state, _ = _plan_text(tmp_path, text)
    assert state["warnings"] == [
        "repeated key 'note' in task 'a'; only the last value was used",
        "ignored unknown field 'note' in task 'a'",
    ]


def test_unknown_field_warning_lists_at_most_ten_tasks(tmp_path):
    state, _ = _plan(tmp_path, [{"id": f"t{n}", "extra": 1} for n in range(12)])
    listed = ", ".join(f"'t{n}'" for n in range(10))
    assert state["warnings"] == [
        f"ignored unknown field 'extra' in tasks {listed} and 2 more"
    ]


def test_every_repeated_key_in_every_task_is_named_by_id(tmp_path):
    state, _ = _plan_text(
        tmp_path,
        '[{"title": "a", "title": "b", "due_date": null, "due_date": null}, {"id": "x", "id": "y"}]',
    )
    assert state["warnings"] == [
        "repeated key 'title' in task 'task-1'; only the last value was used",
        "repeated key 'due_date' in task 'task-1'; only the last value was used",
        "repeated key 'id' in task 'y'; only the last value was used",
    ]


def test_an_id_that_cannot_be_encoded_still_plans(tmp_path):
    state, plan = _plan_text(tmp_path, '[{"id": "\\ud800", "title": "A"}]')
    assert state["tasks"][0]["id"] == "\ud800"
    assert "1. A  (id ?)" in plan.splitlines()
