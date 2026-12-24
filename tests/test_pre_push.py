"""The leak gate as a pre-push hook, mostly through a real `git push` to a bare repository."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "scripts" / "demo" / "leak_scan.py"
sys.path.insert(0, str(SCRIPT.parent))

import leak_scan  # noqa: E402
from test_leak_gate import (  # noqa: E402, F401  (ocr is a fixture)
    HOME_PATH,
    LEAKING,
    _commit,
    _git,
    _isolate_git,
    _png,
    _write,
    ocr,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

PRIVATE_IP = "10." + "1.2.3"
ZEROS = "0" * 40


def _out(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout.strip()


def _gate(repo, *args):
    return subprocess.run(
        [sys.executable, str(repo / "scripts/demo/leak_scan.py"), *args],
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        capture_output=True,
        text=True,
        timeout=120,
    )


def _push(repo, *args):
    """Returns (exit code, everything the push printed)."""
    result = subprocess.run(
        ["git", "-C", str(repo), "push", *args],
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        capture_output=True,
        text=True,
        timeout=300,
    )
    return result.returncode, result.stdout + result.stderr


def _blocked(repo, *args):
    code, output = _push(repo, *args)
    assert code != 0 and "LEAK " in output, output
    return "\n".join(line for line in output.splitlines() if line.startswith("LEAK "))


def _passes(repo, *args):
    code, output = _push(repo, *args)
    assert code == 0, output
    return output


def _change(repo, content, message="work", name="src/app.py"):
    _write(repo, name, content)
    _commit(repo, message)


def _bare(path):
    subprocess.run(["git", "init", "-q", "--bare", str(path)], check=True, timeout=60)
    return path


@pytest.fixture
def work(tmp_path, monkeypatch):
    """A repository with one pushed commit and the hook installed."""
    _isolate_git(monkeypatch)
    _bare(tmp_path / "remote.git")
    repo = tmp_path / "work"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(repo, "config", "user.name", "Demo Person")
    _git(repo, "config", "user.email", "demo@example.com")
    _write(repo, "src/app.py", "x = 1\n")
    _commit(repo, "base")
    _git(repo, "remote", "add", "origin", str(tmp_path / "remote.git"))
    _git(repo, "push", "-q", "origin", "main")
    # The gate is left out of the history: its self-test names the identity used here.
    _write(repo, ".git/info/exclude", "scripts/\n")
    _write(repo, "scripts/demo/leak_scan.py", SCRIPT.read_bytes())
    installed = _gate(repo, "--install-hook")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    return repo


def test_a_clean_push_goes_through(work):
    _change(work, "x = 2\n")

    assert "scanned 1 pushed commits" in _passes(work, "origin", "main")


def test_a_leak_on_a_branch_that_is_not_checked_out_blocks_the_push(work):
    _git(work, "switch", "-qc", "topic")
    _change(work, HOME_PATH)
    _git(work, "switch", "-q", "main")

    assert "home path" in _blocked(work, "origin", "topic")


def test_a_leak_added_and_removed_before_pushing_blocks_the_push(work):
    _change(work, HOME_PATH)
    _change(work, "x = 1\n")

    assert "home path" in _blocked(work, "origin", "main")


def test_commits_on_a_local_upstream_are_not_taken_as_pushed(work):
    _change(work, HOME_PATH)
    _git(work, "branch", "keep")
    _git(work, "switch", "-qc", "topic")
    _git(work, "branch", "-q", "--set-upstream-to=keep")

    assert "home path" in _blocked(work, "origin", "topic")


def test_a_leak_in_a_commit_message_blocks_the_push(work):
    _git(work, "commit", "-q", "--allow-empty", "-m", f"built in {HOME_PATH}")

    assert "commit message" in _blocked(work, "origin", "main")


def test_a_leak_in_a_tag_message_blocks_the_push(work):
    _git(work, "tag", "-a", "v1", "-m", f"built in {HOME_PATH}")

    assert "home path" in _blocked(work, "origin", "v1")


def test_a_tag_on_a_file_cannot_be_scanned_so_it_blocks_the_push(work):
    _git(work, "tag", "blob", _out(work, "rev-parse", "HEAD:src/app.py"))

    assert "cannot scan" in _blocked(work, "origin", "blob")


def test_a_leak_in_a_branch_name_blocks_the_push_without_repeating_it(work):
    _git(work, "branch", PRIVATE_IP)

    findings = _blocked(work, "origin", PRIVATE_IP)

    assert "private ip" in findings and PRIVATE_IP not in findings


def test_author_names_and_addresses_in_a_message_are_expected(work):
    address = "noreply@" + "company.io"  # assembled so this file does not trip the gate
    message = f"Merge work by Demo Person\n\nCo-Authored-By: A <{address}>"
    _git(work, "commit", "-q", "--allow-empty", "-m", message)

    _passes(work, "origin", "main")


def test_content_already_on_the_remote_is_not_reported_again(work):
    _change(work, HOME_PATH)
    _passes(work, "--no-verify", "origin", "main")
    _change(work, "y = 1\n", name="src/other.py")

    _passes(work, "origin", "main")
    _passes(work, "origin", "main:topic")


def test_a_push_to_a_url_leaves_out_what_the_remote_tip_already_holds(work, tmp_path):
    url = str(tmp_path / "remote.git")  # no remote-tracking refs for a bare URL
    _change(work, HOME_PATH)
    _passes(work, "--no-verify", url, "main")
    _change(work, "y = 1\n", name="src/other.py")

    assert "scanned 1 pushed commits" in _passes(work, url, "main")


def test_a_second_remote_is_checked_for_everything_it_lacks(work, tmp_path):
    _change(work, HOME_PATH)
    _passes(work, "--no-verify", "origin", "main")
    mirror = _bare(tmp_path / "mirror.git")

    assert "home path" in _blocked(work, str(mirror), "main")


def test_a_force_push_over_commits_this_clone_never_saw_is_checked(work, tmp_path):
    other = tmp_path / "other"
    _git(
        tmp_path, "clone", "-q", "-b", "main", str(tmp_path / "remote.git"), str(other)
    )
    _git(other, "config", "user.name", "Demo Person")
    _git(other, "config", "user.email", "demo@example.com")
    _change(other, "theirs\n", name="src/theirs.py")
    _git(other, "push", "-q", "origin", "main")
    _change(work, HOME_PATH)

    assert "home path" in _blocked(work, "--force", "origin", "main")


def test_a_binary_file_name_that_is_later_removed_blocks_the_push(work):
    name = f"assets/{PRIVATE_IP}.png"
    _change(work, _png(b"\xff\xff\xff"), name=name)
    (work / name).unlink()
    _commit(work, "remove")

    assert "in a file name" in _blocked(work, "origin", "main")


def test_deleting_a_remote_branch_is_not_blocked(work):
    _passes(work, "origin", "main:extra")
    _write(work, "src/app.py", HOME_PATH)

    _passes(work, "origin", "--delete", "extra")


def test_work_that_is_not_being_pushed_does_not_block(work):
    _change(work, "x = 2\n")
    _write(work, "src/app.py", HOME_PATH)
    _git(work, "add", "src/app.py")
    _write(work, "notes.txt", HOME_PATH)

    _passes(work, "origin", "main")


def test_the_push_is_blocked_if_the_gate_cannot_run(work):
    (work / "scripts/demo/leak_scan.py").unlink()
    _change(work, "x = 2\n")

    code, output = _push(work, "origin", "main")

    assert code != 0, output


def test_a_picture_in_a_pushed_commit_is_read(work, ocr, monkeypatch):  # noqa: F811
    monkeypatch.setattr(leak_scan, "REPO", work)
    _change(work, LEAKING, name="assets/shot.png")
    (work / "assets/shot.png").unlink()
    _commit(work, "remove")
    line = f"refs/heads/main {_out(work, 'rev-parse', 'HEAD')} refs/heads/main {ZEROS}"

    findings, counts = leak_scan.gate_push("origin", [line], {})

    assert any("(OCR)" in finding for finding in findings), findings
    assert counts == {"commits": 2, "ocr images": 1}


@pytest.mark.parametrize("line", ["nonsense", f"a {'1' * 40} b {ZEROS}"])
def test_input_the_hook_cannot_understand_is_a_finding(work, monkeypatch, line):
    monkeypatch.setattr(leak_scan, "REPO", work)

    findings, _ = leak_scan.gate_push("origin", [line], {})

    assert findings and "nothing scanned" in findings[0]


def test_installing_twice_is_harmless(work):
    again = _gate(work, "--install-hook")

    assert again.returncode == 0, again.stderr


def test_an_existing_hook_is_not_overwritten(work):
    hook = work / ".git/hooks/pre-push"
    hook.write_text("#!/bin/sh\necho mine\n")

    result = _gate(work, "--install-hook")

    assert result.returncode != 0
    assert hook.read_text() == "#!/bin/sh\necho mine\n"


def test_installing_is_refused_when_git_looks_for_hooks_elsewhere(work, tmp_path):
    (work / ".git/hooks/pre-push").unlink()
    _git(work, "config", "core.hooksPath", str(tmp_path / "shared-hooks"))

    result = _gate(work, "--install-hook")

    assert result.returncode != 0
    assert not (tmp_path / "shared-hooks").exists()
    assert not (work / ".git/hooks/pre-push").exists()
