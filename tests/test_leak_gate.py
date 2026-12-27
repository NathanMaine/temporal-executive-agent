"""The demo leak gate must not report clean for content it never looked at.

Runs on throwaway git repositories. Needs git only: OCR is replaced by a stand-in.
Planted values are assembled from parts so this file does not trip the gate.
"""

import os
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(PROJECT_ROOT / "scripts" / "demo"))

import leak_scan  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

HOME_PATH = "/Users/" + "somebody"


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, timeout=60
    )


def _write(repo, name, content):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())


def _commit(repo, message):
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)


def _isolate_git(monkeypatch):
    """Keep the caller's git settings and hook variables out of the test."""
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def _new_repo(path):
    path.mkdir()
    _git(path, "init", "-q")
    _git(path, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(path, "config", "user.name", "Demo Person")
    _git(path, "config", "user.email", "demo@example.com")
    _write(path, "README.md", "clean\n")
    _write(path, "src/app.py", "x = 1\n")
    _commit(path, "base")
    _git(path, "update-ref", "refs/remotes/origin/main", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    _isolate_git(monkeypatch)
    path = tmp_path / "repo"
    _new_repo(path)
    monkeypatch.setattr(leak_scan, "REPO", path)
    return path


def _merge(repo, resolution):
    """Merge a side branch, editing src/app.py inside the merge commit itself."""
    _git(repo, "checkout", "-qb", "side")
    _write(repo, "src/side.py", "y = 2\n")
    _commit(repo, "side")
    _git(repo, "checkout", "-q", "main")
    _write(repo, "src/main.py", "z = 3\n")
    _commit(repo, "main")
    _git(repo, "merge", "-q", "--no-commit", "--no-ff", "side")
    _write(repo, "src/app.py", resolution)
    _commit(repo, "merge")


def test_text_added_inside_an_unpushed_merge_commit_is_scanned(repo):
    _merge(repo, f"x = '{HOME_PATH}'\n")

    findings, _ = leak_scan.gate({})

    assert [f.split(": ", 1)[1] for f in findings] == ["home path"], findings
    assert findings[0].startswith("unpushed commit ")


def test_a_clean_unpushed_merge_commit_has_no_findings(repo):
    _merge(repo, "x = 4\n")

    assert leak_scan.gate({})[0] == []


def test_content_merged_in_from_upstream_is_not_reported_again(repo):
    """What a pull brings in is already published; only the merge's own changes count."""
    _git(repo, "checkout", "-qb", "upstream")
    _write(repo, "src/fixture.py", "HOST = '" + "10." + "1.2.3'\n")
    _write(repo, "assets/data.gz", zlib.compress(b"published"))
    _commit(repo, "upstream work")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "checkout", "-q", "main")
    _write(repo, "src/local.py", "y = 2\n")
    _commit(repo, "local work")
    _git(repo, "merge", "-q", "--no-ff", "-m", "pull", "upstream")

    assert leak_scan.gate({})[0] == []


def test_a_leak_typed_into_a_conflict_resolution_is_found(repo):
    _git(repo, "checkout", "-qb", "side")
    _write(repo, "src/app.py", "x = 2\n")
    _commit(repo, "side")
    _git(repo, "checkout", "-q", "main")
    _write(repo, "src/app.py", "x = 3\n")
    _commit(repo, "main")
    with pytest.raises(subprocess.CalledProcessError):  # conflicts
        _git(repo, "merge", "-q", "side")
    _write(repo, "src/app.py", f"x = '{HOME_PATH}'\n")
    _commit(repo, "resolve")

    findings, _ = leak_scan.gate({})

    assert [f.split(": ", 1)[1] for f in findings] == ["home path"], findings


def test_text_added_inside_an_octopus_merge_is_scanned(repo):
    for side in ("one", "two"):
        _git(repo, "checkout", "-q", "-b", side, "main")
        _write(repo, f"src/{side}.py", "y = 2\n")
        _commit(repo, side)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-commit", "one", "two")
    _write(repo, "src/app.py", f"x = '{HOME_PATH}'\n")
    _commit(repo, "octopus")

    findings, _ = leak_scan.gate({})

    assert [f.split(": ", 1)[1] for f in findings] == ["home path"], findings


@pytest.mark.parametrize("setting", ["color.ui", "color.diff"])
def test_colored_git_output_does_not_hide_a_staged_leak(repo, setting):
    _git(repo, "config", setting, "always")
    _write(repo, "src/app.py", HOME_PATH)
    _git(repo, "add", "-A")
    _write(repo, "src/app.py", "x = 1\n")

    assert leak_scan.gate({})[0] == ["staged change: home path"]


# Pictures that only exist in changes must be read, not just searched for bytes.


def _png(rgb):
    chunk = leak_scan._chunk
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (
        leak_scan._PNG_SIGNATURE
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00" + rgb))
        + chunk(b"IEND", b"")
    )


LEAKING = _png(b"\x00\x00\x00")  # stands for a screenshot that shows a home path
CLEAN = _png(b"\xff\xff\xff")


@pytest.fixture
def ocr(monkeypatch):
    """Stand in for tesseract and record every picture that was read."""
    seen = []

    def read(image):
        seen.append(image.read_bytes())
        return HOME_PATH if seen[-1] == LEAKING else "clean"

    real = shutil.which
    monkeypatch.setattr(leak_scan, "_ocr", read)
    monkeypatch.setattr(
        shutil,
        "which",
        lambda name: "tesseract" if name == "tesseract" else real(name),
    )
    return seen


@pytest.mark.parametrize("name", ["docs/shot.png", "assets/shot.png"])
def test_a_replaced_picture_in_an_unpushed_commit_is_read(repo, ocr, name):
    _write(repo, name, LEAKING)
    _commit(repo, "first capture")
    _write(repo, name, CLEAN)
    _commit(repo, "new capture")

    findings, _ = leak_scan.gate({})

    assert len(findings) == 1, findings
    assert findings[0].startswith("unpushed commit ")
    assert findings[0].endswith(f"{name} (OCR): home path")
    assert sorted(ocr) == sorted([LEAKING, CLEAN])  # each picture is read once


def test_a_staged_picture_that_differs_from_the_working_copy_is_read(repo, ocr):
    _write(repo, "docs/shot.png", LEAKING)
    _git(repo, "add", "-A")
    _write(repo, "docs/shot.png", CLEAN)

    findings, _ = leak_scan.gate({})

    assert findings == ["staged change docs/shot.png (OCR): home path"]


def test_an_old_picture_counts_as_a_finding_without_tesseract(repo, monkeypatch):
    _write(repo, "assets/shot.png", LEAKING)
    _commit(repo, "first capture")
    (repo / "assets" / "shot.png").unlink()
    _commit(repo, "remove it")
    real = shutil.which
    monkeypatch.setattr(
        shutil, "which", lambda name: None if name == "tesseract" else real(name)
    )

    findings, _ = leak_scan.gate({})

    assert len(findings) == 1, findings
    assert "assets/shot.png: not read" in findings[0]


# Git calls a file that changes type neither added nor modified.


def _published_link(repo, name, target):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).symlink_to(target)
    _commit(repo, "link")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def test_a_picture_that_replaced_a_symlink_in_an_unpushed_commit_is_read(repo, ocr):
    _published_link(repo, "assets/shot.png", "../README.md")
    (repo / "assets" / "shot.png").unlink()
    _write(repo, "assets/shot.png", LEAKING)
    _commit(repo, "picture instead of link")
    (repo / "assets" / "shot.png").unlink()
    _commit(repo, "remove it")

    findings, _ = leak_scan.gate({})

    assert len(findings) == 1, findings
    assert findings[0].startswith("unpushed commit ")
    assert findings[0].endswith("assets/shot.png (OCR): home path")


def test_a_staged_picture_that_replaced_a_symlink_is_read(repo, ocr):
    _published_link(repo, "assets/shot.png", "../README.md")
    (repo / "assets" / "shot.png").unlink()
    _write(repo, "assets/shot.png", LEAKING)
    _git(repo, "add", "-A")
    (repo / "assets" / "shot.png").unlink()
    (repo / "assets" / "shot.png").symlink_to("../README.md")

    findings, _ = leak_scan.gate({})

    assert findings == ["staged change assets/shot.png (OCR): home path"]


@pytest.mark.parametrize("target", ["no-such-file", HOME_PATH])
def test_a_picture_turned_into_a_symlink_is_judged_by_its_target(repo, ocr, target):
    _write(repo, "assets/shot.png", CLEAN)
    _commit(repo, "picture")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / "assets" / "shot.png").unlink()
    (repo / "assets" / "shot.png").symlink_to(target)
    expected = ["home path"] if target == HOME_PATH else []

    uncommitted = leak_scan.gate({})[0]
    _commit(repo, "link instead of picture")
    committed = leak_scan.gate({})[0]

    for findings in (uncommitted, committed):
        assert sorted({f.rsplit(": ", 1)[1] for f in findings}) == expected, findings


def test_a_link_git_cannot_show_as_text_is_still_searched(repo):
    """Only low-level git commands can store a link with bytes like these; a push sends it."""
    _write(repo, "assets/notes", "clean\n")
    _commit(repo, "file")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    blob = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=b"\0 " + HOME_PATH.encode(),
        check=True,
        capture_output=True,
        timeout=60,
    ).stdout.decode()
    _git(repo, "update-index", "--cacheinfo", f"120000,{blob.strip()},assets/notes")

    staged = leak_scan.gate({})[0]
    _git(repo, "commit", "-qm", "link with bytes")
    committed = leak_scan.gate({})[0]

    assert "staged change assets/notes: home path" in staged, staged
    assert any(
        f.startswith("unpushed commit ") and f.endswith("assets/notes: home path")
        for f in committed
    ), committed


def test_a_picture_turned_into_a_submodule_is_not_read_as_a_picture(repo, ocr):
    _write(repo, "assets/shot.png", CLEAN)
    _commit(repo, "picture")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / "assets" / "shot.png").unlink()
    (repo / "assets" / "shot.png").mkdir()
    gitlink = f"160000,{'1' * 40},assets/shot.png"
    _git(repo, "update-index", "--replace", "--cacheinfo", gitlink)

    staged = leak_scan.gate({})[0]
    _git(repo, "commit", "-qm", "submodule instead of picture")
    committed = leak_scan.gate({})[0]

    assert staged == []
    assert committed == []


# `git replace` changes what git shows locally, not what a push sends.


def test_a_replace_ref_does_not_hide_what_a_push_would_send(repo):
    _write(repo, "src/app.py", HOME_PATH)
    _commit(repo, "leak")
    stand_in = subprocess.run(
        ["git", "-C", str(repo), "commit-tree", "-p", "HEAD~1", "-m", "clean"]
        + ["HEAD~1^{tree}"],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout.strip()
    _git(repo, "replace", "HEAD", stand_in)
    _git(repo, "reset", "-q", "--hard")

    findings, _ = leak_scan.gate({})

    assert any(
        f.startswith("unpushed commit ") and f.endswith("home path") for f in findings
    ), findings


# A `diff` attribute can make git show a binary as text, or text as a binary.


def _published_attributes(repo, line):
    _write(repo, ".gitattributes", line + "\n")
    _commit(repo, "attributes")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


BINARY_LEAK = b"\0" + zlib.compress(HOME_PATH.encode())


def test_a_binary_forced_to_text_in_an_unpushed_commit_is_searched(repo):
    _published_attributes(repo, "*.bin diff")
    _write(repo, "assets/data.bin", BINARY_LEAK)
    _commit(repo, "add")
    (repo / "assets" / "data.bin").unlink()
    _commit(repo, "remove it")

    findings, _ = leak_scan.gate({})

    assert any(
        f.startswith("unpushed commit ") and "assets/data.bin: " in f for f in findings
    ), findings


def test_a_staged_picture_forced_to_text_is_read(repo, ocr):
    _published_attributes(repo, "*.png diff")
    _write(repo, "assets/shot.png", LEAKING)
    _git(repo, "add", "-A")
    _write(repo, "assets/shot.png", CLEAN)

    findings, _ = leak_scan.gate({})

    assert "staged change assets/shot.png (OCR): home path" in findings, findings


def test_a_committed_picture_forced_to_text_is_read(repo, ocr):
    _published_attributes(repo, "*.png diff")
    _write(repo, "assets/shot.png", LEAKING)
    _commit(repo, "add")
    (repo / "assets" / "shot.png").unlink()
    _commit(repo, "remove it")

    findings, _ = leak_scan.gate({})

    assert any(f.endswith("assets/shot.png (OCR): home path") for f in findings), (
        findings
    )


def test_text_marked_as_binary_is_still_searched(repo):
    _published_attributes(repo, "*.py -diff")
    _write(repo, "src/app.py", HOME_PATH)
    _git(repo, "add", "-A")
    _write(repo, "src/app.py", "x = 1\n")

    findings, _ = leak_scan.gate({})

    assert "staged change src/app.py: home path" in findings, findings


def test_a_link_target_is_found_when_attributes_mark_its_path_binary(repo):
    _published_attributes(repo, "*.lnk -diff")
    (repo / "a.lnk").symlink_to(HOME_PATH)
    _git(repo, "add", "-A")
    (repo / "a.lnk").unlink()

    findings, _ = leak_scan.gate({})

    assert "staged change: home path" in findings, findings


def test_a_new_submodule_is_not_read_as_a_file(repo):
    (repo / "vendor").mkdir()
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},vendor")

    staged = leak_scan.gate({})[0]
    _git(repo, "commit", "-qm", "submodule")
    committed = leak_scan.gate({})[0]

    assert staged == []
    assert committed == []


# The staged version is what a commit takes, whatever the path looks like on disk.


def test_a_staged_binary_whose_name_looks_like_a_stage_number_is_read(repo):
    _write(repo, "x.bin", b"\0clean")
    _commit(repo, "clean one")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _write(repo, "0:x.bin", b"\0 " + HOME_PATH.encode())
    _git(repo, "add", "-A")
    (repo / "0:x.bin").unlink()

    findings, _ = leak_scan.gate({})

    assert "staged change 0:x.bin: home path" in findings, findings


def test_a_staged_binary_hidden_by_assume_unchanged_is_read_without_crashing(repo):
    _write(repo, "data.bin", BINARY_LEAK)
    _git(repo, "add", "-A")
    _git(repo, "update-index", "--assume-unchanged", "data.bin")
    (repo / "data.bin").unlink()

    findings, _ = leak_scan.gate({})

    assert any("staged change data.bin: " in f for f in findings), findings


# Past core.bigFileThreshold git leaves a link's target out of the diff.


def test_a_link_target_git_leaves_out_of_the_diff_is_still_searched(repo):
    _git(repo, "config", "core.bigFileThreshold", "10")
    link = repo / "a.lnk"
    link.symlink_to(HOME_PATH)
    _git(repo, "add", "-A")
    link.unlink()
    staged = leak_scan.gate({})[0]

    link.symlink_to(HOME_PATH)
    _commit(repo, "link")
    link.unlink()
    _commit(repo, "remove it")
    committed = leak_scan.gate({})[0]

    assert "staged change a.lnk: home path" in staged, staged
    assert any(
        f.startswith("unpushed commit ") and f.endswith("a.lnk: home path")
        for f in committed
    ), committed


def test_an_unstaged_link_target_git_leaves_out_is_searched(repo):
    _git(repo, "config", "core.bigFileThreshold", "10")
    (repo / "src" / "app.py").unlink()
    (repo / "src" / "app.py").symlink_to(HOME_PATH)

    findings, _ = leak_scan.gate({})

    assert any(
        f.startswith("uncommitted change") and f.endswith("home path") for f in findings
    ), findings


# A git hook exports GIT_DIR, which overrides `git -C <temporary repository>`.


def test_self_test_leaves_the_repository_named_by_git_dir_alone(tmp_path, monkeypatch):
    _isolate_git(monkeypatch)
    victim = tmp_path / "victim"
    _new_repo(victim)
    _git(victim, "config", "user.name", "Real Person")

    def snapshot():
        return {
            str(path.relative_to(victim)): path.read_bytes()
            for path in [
                victim / ".git" / "config",
                *(victim / ".git" / "refs").rglob("*"),
            ]
            if path.is_file()
        }

    before = snapshot()

    result = subprocess.run(
        [
            sys.executable,
            str(PROJECT_ROOT / "scripts/demo/leak_scan.py"),
            "--self-test",
        ],
        env=dict(
            os.environ,
            GIT_DIR=str(victim / ".git"),
            PYTHONDONTWRITEBYTECODE="1",
        ),
        capture_output=True,
        text=True,
        timeout=300,
    )

    assert snapshot() == before
    assert result.returncode == 0, result.stderr


VALUE = "zebrafish-9931"


@pytest.mark.parametrize(
    "line",
    [
        f"A={VALUE}",
        f"A={VALUE} # prod",
        f"A={VALUE}\t# prod",
        f'A="{VALUE}"',
        f'A="{VALUE}" # prod',
        f"A='{VALUE}' # prod",
        f'A="{VALUE}"# prod',
        f'export A="{VALUE}"\t# the "old" one',
        f'A="{VALUE}',  # no closing quote
    ],
)
def test_an_env_value_is_read_without_quotes_or_comment(repo, line):
    _write(repo, ".env", line + "\n")

    assert leak_scan.build_blocklist().get(VALUE) == ".env value"


@pytest.mark.parametrize(
    ("line", "value"),
    [
        ('A="zebra # fish" # prod', "zebra # fish"),
        ("A='zebra\"fish' # prod", 'zebra"fish'),
        ('A="say \\"zebra\\" now" # prod', 'say "zebra" now'),
        ('A="say \\"zebra\\" now" # prod', 'say \\"zebra\\" now'),
    ],
)
def test_what_is_inside_the_quotes_is_kept_whole(repo, line, value):
    _write(repo, ".env", line + "\n")

    assert leak_scan.build_blocklist().get(value) == ".env value"


def test_an_empty_env_value_with_a_comment_adds_nothing(repo):
    _write(repo, ".env", 'A=""  # not set yet\n')

    assert ".env value" not in leak_scan.build_blocklist().values()


@pytest.mark.parametrize("name", ["services/api/.env", "services/api/.env.local"])
def test_an_env_file_below_the_top_folder_is_read(repo, name):
    _write(repo, name, f"A={VALUE}\n")

    assert leak_scan.build_blocklist().get(VALUE) == ".env value"


@pytest.mark.parametrize(
    "folder",
    [
        "node_modules/pkg",
        ".venv/lib",
        "venv",
        ".tox/py312",
        ".nox/tests",
        "env/lib/python3.12/site-packages/pkg",
    ],
)
def test_env_files_of_installed_packages_are_not_read(repo, folder):
    _write(repo, f"{folder}/.env", f"A={VALUE}\n")

    assert VALUE not in leak_scan.build_blocklist()


@pytest.mark.parametrize(
    ("line", "value"),
    [
        (f'A="{VALUE}\\"', f"{VALUE}\\"),  # the backslash takes the closing quote
        (f'A=""{VALUE}', VALUE),  # a shell joins the two
        (f"A=''{VALUE}", VALUE),
        ('A="zebra"fish-9931 # prod', "zebrafish-9931"),
        ("A='don\\'t-tell-9931' # prod", "don't-tell-9931"),
        (f"A='{VALUE}\\'", f"{VALUE}\\"),  # a shell keeps this backslash
    ],
)
def test_an_env_line_that_is_not_one_plain_string_is_still_matched(repo, line, value):
    _write(repo, ".env", line + "\n")

    assert leak_scan.build_blocklist().get(value) == ".env value"


@pytest.mark.parametrize("suffix", ["example", "sample", "template", "dist"])
def test_placeholders_in_a_template_below_the_top_folder_are_not_secrets(repo, suffix):
    _write(repo, f"services/api/.env.{suffix}", f"A={VALUE}\n")

    assert VALUE not in leak_scan.build_blocklist()


def test_a_template_in_the_top_folder_is_read_as_before(repo):
    _write(repo, ".env.example", f"A={VALUE}\n")

    assert VALUE in leak_scan.build_blocklist()


@pytest.mark.skipif(
    os.name != "posix" or os.geteuid() == 0, reason="needs file permissions to apply"
)
def test_an_env_file_that_cannot_be_read_stops_the_gate_by_name(repo):
    _write(repo, "data/.env", f"A={VALUE}\n")
    (repo / "data/.env").chmod(0)

    with pytest.raises(RuntimeError, match=r"cannot read .*data.\.env"):
        leak_scan.build_blocklist()


@pytest.mark.skipif(
    os.name != "posix" or os.geteuid() == 0, reason="needs file permissions to apply"
)
def test_a_folder_that_cannot_be_listed_is_named(repo, capsys):
    (repo / "locked").mkdir()
    (repo / "locked").chmod(0o300)
    try:
        leak_scan.build_blocklist()
    finally:
        (repo / "locked").chmod(0o700)

    assert "locked" in capsys.readouterr().err


@pytest.mark.skipif(
    os.name != "posix" or os.geteuid() == 0, reason="needs file permissions to apply"
)
@pytest.mark.parametrize("is_file_raises", [True, False])
def test_an_env_file_in_a_folder_that_cannot_be_entered_stops_the_gate(
    repo, monkeypatch, is_file_raises
):
    if not is_file_raises:  # Python 3.14's is_file() answers False instead
        monkeypatch.setattr(Path, "is_file", lambda self: os.path.isfile(self))
    _write(repo, "data/.env", f"A={VALUE}\n")
    (repo / "data").chmod(0o600)
    try:
        with pytest.raises(RuntimeError, match=r"cannot read .*data.\.env"):
            leak_scan.build_blocklist()
    finally:
        (repo / "data").chmod(0o700)


@pytest.mark.parametrize("text", ["by zq today", "/srv/zq/notes", "zq_laptop", "ZQ."])
def test_a_short_name_is_found_as_a_whole_word(text):
    assert leak_scan.scan_text(text, {"zq": "os username"}) == {"os username"}


@pytest.mark.parametrize("text", ["zqx", "azq", "zq9"])
def test_a_short_name_inside_a_longer_word_is_not_found(text):
    assert not leak_scan.scan_text(text, {"zq": "os username"})


@pytest.mark.parametrize("name", ["zq", "zqv"])
def test_a_short_user_name_is_on_the_blocklist(repo, monkeypatch, name):
    monkeypatch.setenv("USER", name)

    assert leak_scan.build_blocklist().get(name) == "os username"


def test_a_one_character_name_is_still_left_out(repo, monkeypatch):
    monkeypatch.setenv("USER", "q")

    assert "q" not in leak_scan.build_blocklist()


def test_a_short_folder_two_levels_up_is_not_treated_as_a_name(tmp_path, monkeypatch):
    path = tmp_path / "zq" / "work" / "repo"
    path.parent.mkdir(parents=True)
    _isolate_git(monkeypatch)
    _new_repo(path)
    monkeypatch.setattr(leak_scan, "REPO", path)

    assert "zq" not in leak_scan.build_blocklist()


@pytest.mark.parametrize(
    "text",
    [
        "PIN=482",
        'PIN="482"',
        "PIN: 482",
        '"PIN": "482"',
        "export PIN = '482'",
        'os.environ["PIN"] = "482"',
    ],
)
def test_a_short_env_value_is_found_next_to_its_name(repo, text):
    _write(repo, ".env", "export PIN=482  # door\n")

    assert ".env setting" in leak_scan.scan_text(text, leak_scan.build_blocklist())


@pytest.mark.parametrize(
    "text",
    # The last is a variable in code: the name must be written as the file writes it.
    ["482", "room 482", "PIN=4820", "PIN=481", "SPIN=482", "DB_PIN=482", "pin = 482"],
)
def test_a_short_env_value_away_from_its_name_is_not_found(repo, text):
    _write(repo, ".env", "PIN=482\n")

    assert ".env setting" not in leak_scan.scan_text(text, leak_scan.build_blocklist())


@pytest.mark.parametrize("line", ["DEBUG=1", "A=", 'A="  "', "=ab", "# A=ab"])
def test_an_env_line_with_nothing_to_match_adds_no_setting(repo, line):
    _write(repo, ".env", line + "\n")

    assert ".env setting" not in leak_scan.build_blocklist().values()


def test_short_values_are_not_searched_for_in_picture_bytes():
    blocklist = {"zq": "os username", "A=zq": ".env setting"}
    data = b"\xff\xd8\x00 A=zq \x00\xff\xd9"

    assert not leak_scan.scan_bytes(data, blocklist, ".jpg")


def test_the_self_test_passes_with_short_values(repo, monkeypatch):
    monkeypatch.setenv("USER", "zq")
    _write(repo, ".env", "Pin=4x\n")

    leak_scan.self_test()


# One value can be two identifiers, and the blocklist keeps one label for it.


def test_the_self_test_passes_when_the_git_name_is_the_login_name(repo, monkeypatch):
    monkeypatch.setenv("USER", "demoperson")
    _git(repo, "config", "user.name", "demoperson")

    leak_scan.self_test()


def test_the_self_test_passes_for_a_clone_directly_under_home(repo, monkeypatch):
    monkeypatch.setattr(leak_scan.Path, "home", classmethod(lambda cls: repo.parent))

    leak_scan.self_test()


def test_the_self_test_passes_when_an_env_value_is_the_login_name(repo, monkeypatch):
    monkeypatch.setenv("USER", "demoperson")
    _write(repo, ".env", "OWNER=demoperson\n")

    leak_scan.self_test()


# Some letters come back different from upper case: `µ`, `ß`, and the dotless `ı`.


@pytest.mark.parametrize("value", ["unit-µs-long", "Straße-1234", "kapı-lock-77"])
def test_the_self_test_passes_with_a_value_that_changes_in_upper_case(repo, value):
    _write(repo, ".env", f"NOTE={value}\n")

    leak_scan.self_test()


def test_the_self_test_passes_with_such_a_git_name(repo):
    _git(repo, "config", "user.name", "Demo Strauß")

    leak_scan.self_test()


@pytest.mark.parametrize("value", ["unit-µs-long", "Straße-1234"])
def test_an_upper_cased_copy_of_such_a_value_is_found(repo, value):
    _write(repo, ".env", f"NOTE={value}\n")

    blocklist = leak_scan.build_blocklist()

    assert ".env value" in leak_scan.scan_text(value.upper(), blocklist)


def test_the_self_test_fails_when_the_length_filter_drops_identifiers(
    repo, monkeypatch
):
    monkeypatch.setattr(leak_scan, "_long_enough", lambda value, category: False)

    with pytest.raises(AssertionError):
        leak_scan.self_test()


@pytest.mark.parametrize("missing", ["login name", "home directory", "folder above"])
def test_the_self_test_fails_when_an_identifier_is_not_looked_for(
    repo, monkeypatch, missing
):
    monkeypatch.setenv("USER", "demoperson")
    value = {
        "login name": "demoperson",
        "home directory": str(Path.home()),
        "folder above": str(repo.parent),
    }[missing]
    whole = leak_scan.build_blocklist()
    assert value in whole
    del whole[value]
    monkeypatch.setattr(leak_scan, "build_blocklist", lambda: whole)

    with pytest.raises(AssertionError):
        leak_scan.self_test()


@pytest.mark.parametrize(
    "text",
    [
        'os.getenv("PIN", "482")',
        'os.getenv("PIN") or "482"',
        'process.env.PIN || "482"',
        'process.env.PIN ?? "482"',
        "${PIN:-482}",
        "PIN := 482",
        'PIN: str = "482"',
        '{\\"PIN\\": \\"482\\"}',
        "Set PIN=482.",
    ],
)
def test_a_short_env_value_written_as_a_fallback_or_escaped_is_found(repo, text):
    _write(repo, ".env", "PIN=482\n")

    assert ".env setting" in leak_scan.scan_text(text, leak_scan.build_blocklist())


@pytest.mark.parametrize(
    "text",
    ["PIN = 482.5", "PIN: 482-a", "PIN:\n482", "PIN=\n\n482", '["PIN", 4820]'],
)
def test_a_short_env_value_is_not_matched_into_the_next_thing(repo, text):
    _write(repo, ".env", "PIN=482\n")

    assert ".env setting" not in leak_scan.scan_text(text, leak_scan.build_blocklist())


@pytest.mark.parametrize("name", [".env.example", ".env.local.template"])
def test_a_short_placeholder_in_a_top_folder_template_is_not_a_setting(repo, name):
    _write(repo, name, "PORT=80\n")

    assert ".env setting" not in leak_scan.build_blocklist().values()


@pytest.mark.parametrize("word", ["on", "off", "no", "yes", "No"])
def test_a_switch_is_not_a_secret(repo, word):
    _write(repo, ".env", f"DEBUG={word}\n")

    assert ".env setting" not in leak_scan.build_blocklist().values()


@pytest.mark.parametrize("content", [b"\xef\xbb\xbfPIN=482\n", b"export\tPIN=482\n"])
def test_the_name_is_read_past_a_byte_order_mark_or_a_tab(repo, content):
    _write(repo, ".env", content)

    assert leak_scan.build_blocklist().get("PIN=482") == ".env setting"


def test_a_short_path_above_the_repository_is_not_treated_as_a_name(monkeypatch):
    monkeypatch.setattr(leak_scan, "REPO", Path("/w/repo"))
    monkeypatch.setattr(leak_scan, "_setting", lambda *args: "")
    monkeypatch.setattr(leak_scan, "_env_files", lambda: [])

    assert "/w" not in leak_scan.build_blocklist()


@pytest.mark.parametrize(
    "name",
    [
        "prod.env",
        ".secrets.env",
        "docker/common.env",
        "services/api/app-prod.env",
        "services/example-api.env",  # `example` is not what kind of file it is
    ],
)
def test_a_file_named_something_dot_env_is_read(repo, name):
    _write(repo, name, f"A={VALUE}\n")

    assert leak_scan.build_blocklist().get(VALUE) == ".env value"


def test_a_short_value_in_a_file_named_something_dot_env_is_read(repo):
    _write(repo, "prod.env", "PIN=482\n")

    assert leak_scan.build_blocklist().get("PIN=482") == ".env setting"


@pytest.mark.parametrize(
    "name",
    [
        "example.env",
        "Example.env",
        ".example.env",
        "app.template.env",
        "prod-sample.env",
        "services/api/dist.env",
        "services/api/sample.env",
    ],
)
def test_a_template_named_something_dot_env_is_not_read(repo, name):
    _write(repo, name, f"A={VALUE}\n")

    assert VALUE not in leak_scan.build_blocklist()


@pytest.mark.parametrize(
    "name",
    ["config.env.js", "prod.env.example", "environment", "node_modules/pkg/prod.env"],
)
def test_a_file_that_is_not_the_projects_env_file_is_not_read(repo, name):
    _write(repo, name, f"A={VALUE}\n")

    assert VALUE not in leak_scan.build_blocklist()


@pytest.mark.parametrize(
    "name",
    [
        "prod.env.local",
        "app.env.production",
        "services/api/db.env.bak",
        "config.env.bak-cutover-20261119-215106",  # a suffix no list would name
        "PROD.ENV.LOCAL",
        "example.env.local",  # a filled-in copy of the template
        "load.env.sh",
        "prod.env~",  # an editor's backup
        "prod.env-backup",
        "prod.env_old",
        "prod.env-20261119",
        "prod.env copy",
        "prod.env (copy)",
        "prod.env2",
        "#prod.env#",  # an editor's autosave
        "services/api/db.env-bak~",
        "prod.envbak",
        "prod-env.bak",
        "prod_env.old",
        "env.backup",
        "services/api/db-env.orig",
        "PROD-ENV.BAK2",
        "prod-env.backup-20261119~",
        "prod-env.local",
        "env.production",
        "prod_env.staging",
        "services/api/db-env.dev",
        "PROD-ENV.LOCAL~",
        "prod-env.local.bak",
        "prod-env.qa-2026",
        "env.development.local",
        "prod-env.dev.local",
        "env.test.local.bak",
        "prod.envold",
        "prod.envorig",
        "prod.envbk",
        "prod.envbkp",
        "prod.envbkup",
        "prod.envsav",
        "prod.envtemp",
        "prod.envsaved",
        "prod.envcopy",
        "prod.envbackup-20261119",
        "PROD.ENVBAK2",
        "load.env-prod.sh",
        "prod.env-before-template-change",  # only the last word names a template
    ],
)
def test_a_file_named_something_dot_env_dot_something_is_read(repo, name):
    _write(repo, name, f"A={VALUE}\n")

    assert leak_scan.build_blocklist().get(VALUE) == ".env value"


def test_a_short_value_in_a_file_named_prod_env_local_is_read(repo):
    _write(repo, "prod.env.local", "PIN=482\n")

    assert leak_scan.build_blocklist().get("PIN=482") == ".env setting"


@pytest.mark.parametrize(
    "name",
    [
        "secrets.env.example",
        "app.env.sample",
        "app.env.local.template",
        "prod.env.dist",
        "next.env.d.ts",
        "test.env.py",
        "setup.env.md",
        "app.env.j2",
        "app.env.tmpl",
        "app.env.tpl",
        "app.env.example.bak",
        "app.env.example~",
        "prod.env.sops",
        "prod.env.enc",
        "prod.env.asc",
        "env.env.d.mts",
        "vite.env.js.map",
        "setup.env.rst",
        "config.env-vars.test.ts",
        "app.env-loader.js",
        "app.env-example",
        "app.env_sample",
        "prod.env-example.bak",
        "prod.env-backup.enc",
        "main.environment.md",
        "settings.environment",
        "virtualenv.bak",  # `env` is only the end of a longer word
        "set-env.sh",
        "set-env-new.sh",  # without `.env`, only the ending names a copy
        "env.py.orig",
        "vite-env.d.ts",
        "conda-env.yaml",
        "prod-env.bakery",
        "prod-env.bak.example",
        "env.old.ts",
        "conda-env.dev.yml",  # only the last ending says where it runs
        "set-env.dev.sh",
        "env.prod.ts",
        "env.test-utils.sh",
        "prod-env.locale",
        "env.devcontainer",
        "virtualenv.local",
        "prod-env.local.example",
        "env.dev.local.sh",
        "env.eu.local",  # every ending has to say where it runs
        "proxy.envoy",
        "red.envelope",
        "app.envnewrelic",  # `new` is only the start of a longer word
        "app.envtemplate",
        "app.envbak.example",
        "config.envold.ts",
        "node_modules/pkg/prod.env-backup",
        "app.env-local-example",
        "app.env (example)",
        "app.env_prod_sample",
        "config.env_test.go",
        "set.env-vars.rs",
        "load.env_helper.rb",
        "docs/setup.env-vars.svg",
        "docs/setup.env-guide.html",
        "node_modules/pkg/prod.env.local",
    ],
)
def test_a_template_or_source_file_with_env_in_its_name_is_not_read(repo, name):
    _write(repo, name, f"A={VALUE}\n")

    assert VALUE not in leak_scan.build_blocklist()


@pytest.mark.parametrize("name", ["PROD.ENV", "prod.Env", ".ENV"])
def test_an_env_file_named_in_capitals_is_read(repo, name):
    _write(repo, name, f"A={VALUE}\n")

    assert leak_scan.build_blocklist().get(VALUE) == ".env value"


def test_binary_data_in_a_dot_env_file_adds_no_junk(repo):
    # 3D engines call their environment textures `.env`.
    junk = b"\x00\x89k=\x01\x02abcd\x00\n\xff\xfeq=wxyz\x00\x80\nA=\x07bell-9931\n"
    _write(repo, "public/studio.env", junk)

    assert ".env value" not in leak_scan.build_blocklist().values()


def test_a_stray_nul_does_not_hide_the_other_lines(repo):
    _write(repo, "prod.env", f"# \x00\nA={VALUE}\n")

    assert leak_scan.build_blocklist().get(VALUE) == ".env value"


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be"])
def test_an_env_file_saved_as_utf_16_is_read(repo, encoding):
    text = f"A={VALUE}\n"
    bom = b"\xfe\xff" if encoding == "utf-16-be" else b""
    _write(repo, "prod.env", bom + text.encode(encoding))

    assert leak_scan.build_blocklist().get(VALUE) == ".env value"
