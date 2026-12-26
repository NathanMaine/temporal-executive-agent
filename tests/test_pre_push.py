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


def _url(repo):
    return _out(repo, "remote", "get-url", "--push", "origin")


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

    findings, counts = leak_scan.gate_push("origin", _url(work), [line], {})

    assert any("(OCR)" in finding for finding in findings), findings
    assert counts == {"commits": 2, "ocr images": 1}


@pytest.mark.parametrize("line", ["nonsense", f"a {'1' * 40} b {ZEROS}"])
def test_input_the_hook_cannot_understand_is_a_finding(work, monkeypatch, line):
    monkeypatch.setattr(leak_scan, "REPO", work)

    findings, _ = leak_scan.gate_push("origin", _url(work), [line], {})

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


def _raw_commit(repo, extra_headers, message):
    """Commit an object written by hand, for headers that `git commit` will not produce."""
    head = _out(repo, "rev-parse", "HEAD")
    tree = _out(repo, "rev-parse", "HEAD^{tree}")
    who = "Demo Person <demo@example.com> 1700000000 +0000"
    body = (
        f"tree {tree}\nparent {head}\nauthor {who}\ncommitter {who}\n"
        f"{extra_headers}\n{message}\n"
    )
    sha = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-t", "commit", "-w", "--stdin"],
        input=body,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout.strip()
    _git(repo, "update-ref", "refs/heads/main", sha)


def test_tracking_refs_from_an_old_remote_url_are_not_trusted(work, tmp_path):
    _change(work, HOME_PATH)
    _passes(work, "--no-verify", "origin", "main")
    public = _bare(tmp_path / "public.git")
    _git(work, "remote", "set-url", "origin", str(public))

    assert "home path" in _blocked(work, "origin", "main")


def test_a_branch_deleted_on_the_server_is_scanned_again(work, tmp_path):
    _git(work, "switch", "-qc", "leak")
    _change(work, HOME_PATH)
    _passes(work, "--no-verify", "origin", "leak")
    _git(tmp_path / "remote.git", "update-ref", "-d", "refs/heads/leak")

    assert "home path" in _blocked(work, "origin", "leak:again")


def test_a_leak_in_a_merged_tag_header_blocks_the_push(work):
    header = (
        f"mergetag object {ZEROS}\n type commit\n tag side\n \n built in {HOME_PATH}\n"
    )
    _raw_commit(work, header, "merge side")

    assert "home path" in _blocked(work, "origin", "main")


def test_an_encoding_header_does_not_hide_a_message(work):
    # An even byte count, so that git's conversion from UTF-16 succeeds and garbles it.
    _raw_commit(work, "encoding UTF-16\n", f"built  in {HOME_PATH}")

    assert "home path" in _blocked(work, "origin", "main")


def test_a_log_encoding_setting_does_not_hide_a_message(work):
    _git(work, "config", "i18n.logOutputEncoding", "UTF-16")
    _git(work, "commit", "-q", "--allow-empty", "-m", f"built in {HOME_PATH}")

    assert "home path" in _blocked(work, "origin", "main")


def test_the_name_stored_inside_a_tag_is_scanned(work):
    _git(work, "tag", "-a", PRIVATE_IP, "-m", "release")

    assert "private ip" in _blocked(
        work, "origin", f"refs/tags/{PRIVATE_IP}:refs/tags/v1"
    )


def test_a_source_revision_with_spaces_is_understood(work):
    _change(work, "x = 2\n", message="clean change")

    _passes(work, "origin", "HEAD^{/clean change}:refs/heads/topic")


def test_a_branch_name_with_a_home_folder_in_it_is_not_a_home_path(work):
    branch = (
        "feature/" + "home/redesign"
    )  # assembled so this file does not trip the gate
    _git(work, "branch", branch)

    _passes(work, "origin", branch)


def test_tags_on_files_already_on_the_remote_do_not_break_a_push(work):
    for name, rev in (("blob", "HEAD:src/app.py"), ("tree", "HEAD^{tree}")):
        _git(work, "tag", name, _out(work, "rev-parse", rev))
    _passes(work, "--no-verify", "origin", "blob", "tree")
    _change(work, "x = 2\n")

    assert "scanned 1 pushed commits" in _passes(work, "origin", "main")


def test_env_values_from_the_main_worktree_apply_in_a_linked_one(work, tmp_path):
    value = "zzqq" + "value12345"
    _write(work, ".env", f"API_TOKEN={value}\n")
    linked = tmp_path / "linked"
    _git(work, "worktree", "add", "-q", str(linked), "-b", "feature")
    _write(linked, "scripts/demo/leak_scan.py", SCRIPT.read_bytes())
    _change(linked, f"token = '{value}'\n")

    assert ".env value" in _blocked(linked, "origin", "feature")


def test_a_remote_that_cannot_be_listed_means_more_is_scanned(
    work, tmp_path, monkeypatch
):
    monkeypatch.setattr(leak_scan, "REPO", work)
    _change(work, "x = 2\n")
    line = f"refs/heads/main {_out(work, 'rev-parse', 'HEAD')} refs/heads/main {ZEROS}"
    missing = str(tmp_path / "missing.git")

    findings, counts = leak_scan.gate_push(missing, missing, [line], {})

    assert findings == [] and counts["commits"] == 2


def test_a_rewritten_fetch_url_is_not_taken_for_the_push_target(work, tmp_path):
    public, mirror = str(tmp_path / "remote.git"), str(_bare(tmp_path / "mirror.git"))
    _change(work, HOME_PATH)
    _passes(work, "--no-verify", mirror, "main")  # only the mirror has it
    _git(work, "config", f"url.{mirror}.insteadOf", public)
    _git(work, "config", f"url.{public}.pushInsteadOf", public)

    assert "home path" in _blocked(work, "origin", "main")
    assert "home path" in _blocked(work, public, "main")


def test_a_blocked_push_suggests_fetching(work):
    _change(work, HOME_PATH)

    _, output = _push(work, "origin", "main")

    assert "git fetch" in output, output


def test_the_remote_is_asked_with_its_own_settings(work, tmp_path):
    used = tmp_path / "used"
    wrapper = tmp_path / "upload-pack"
    wrapper.write_text(f'#!/bin/sh\ntouch "{used}"\nexec git-upload-pack "$@"\n')
    wrapper.chmod(0o755)
    _git(work, "config", "remote.origin.uploadpack", str(wrapper))
    _change(work, "x = 2\n")

    _passes(work, "origin", "main:topic")

    assert used.exists()


def test_commit_headers_are_not_mistaken_for_a_leak(work):
    _change(work, "x = 2\n")
    _write(
        work, ".env", "ADMIN_EMAIL=demo@example.com\n"
    )  # after the commit: not pushed

    _passes(work, "origin", "main")


def test_a_message_line_that_looks_like_a_header_is_still_scanned(work):
    message = f"notes\n\nauthor {HOME_PATH} <a@example.com> 1700000000 +0000"
    _git(work, "commit", "-q", "--allow-empty", "-m", message)

    assert "home path" in _blocked(work, "origin", "main")


def test_git_failing_before_the_scan_is_reported_as_a_finding(work, tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            str(work / "scripts/demo/leak_scan.py"),
            "--pre-push",
            "a",
            "b",
        ],
        input="",
        env=dict(
            os.environ, GIT_DIR=str(tmp_path / "gone"), PYTHONDONTWRITEBYTECODE="1"
        ),
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "LEAK nothing scanned" in result.stdout, result.stderr


def test_a_quoted_env_value_from_a_subfolder_blocks_the_push(work):
    value = "zzqq" + "value12345"
    _write(work, "services/.env", f'API_TOKEN="{value}" # prod\n')
    _write(work, ".git/info/exclude", "scripts/\n.env\n")
    _change(work, f"token = '{value}'\n")

    assert ".env value" in _blocked(work, "origin", "main")


@pytest.mark.parametrize("name", ["prod.env", "prod.env.local", "prod.env-backup", "prod.envbak", "prod-env.bak", "prod-env.local"])
def test_a_value_from_a_prod_env_file_blocks_the_push(work, name):
    _write(work, ".git/info/exclude", f"scripts/\n{name}\n")
    _write(work, name, "DB_PASSWORD=" + "zebra-fish-9931\n")
    _change(work, "password = 'zebra-fish-9931'\n")

    assert ".env value" in _blocked(work, "origin", "main")
