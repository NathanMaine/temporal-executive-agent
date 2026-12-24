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
