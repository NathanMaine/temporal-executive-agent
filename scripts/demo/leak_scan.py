"""Leak gate for publishable files: local identity, secrets, private IPs, real emails.

Run by hand, it reads the README, docs/, scripts/demo/, untracked files, and what is staged,
modified or committed but not pushed. As a git pre-push hook it reads what that push sends.
Anything it cannot read is reported, never passed over. Identifiers are collected from this
machine at run time and held in memory only. Findings name the category and the location,
never the matched value.

    python scripts/demo/leak_scan.py                 # scan; needs git, tesseract and ffmpeg
    python scripts/demo/leak_scan.py --install-hook  # scan every push from this clone
    python scripts/demo/leak_scan.py --self-test     # prove the gate catches planted leaks
"""

from __future__ import annotations

import argparse
import getpass
import os
import platform
import re
import shutil
import socket
import struct
import stat
import subprocess
import sys
import tempfile
import zlib
from collections.abc import Iterable, Iterator
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

_SECRETS = {
    "api key (sk-)": r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{8,}",
    "stripe key": r"(?<![A-Za-z0-9])[srp]k_live_[A-Za-z0-9]{16,}",
    "github token": r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}",
    "hugging face token": r"(?<![A-Za-z0-9])hf_[A-Za-z0-9]{20,}",
    "slack token": r"xox[abprs]-[A-Za-z0-9-]{10,}",
    "google api key": r"AIza[A-Za-z0-9_-]{35}",
    "aws access key": r"AKIA[0-9A-Z]{16}",
    "bearer token": r"Bearer\s+[A-Za-z0-9._~+/-]{16,}",
    "jwt": r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
}
_PRIVATE_V4 = (
    r"10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}"
    r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2}|169\.254(?:\.\d{1,3}){2}"
)
_PATTERNS = {
    **_SECRETS,
    "private ip": rf"(?<!\d)(?<!\d\.)(?:{_PRIVATE_V4})(?!\.?\d)",
    "private ipv6": r"(?i)(?<![0-9a-z:])(?:f[cd][0-9a-f]{2}|fe80):[0-9a-f]{0,4}:[0-9a-f:]*",
    "home path": r"(?:/Users/|/home/|[A-Za-z]:\\{1,2}Users\\{1,2})[A-Za-z0-9._-]+",
}
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})")
_RESERVED = re.compile(
    r"(?:^|\.)(?:example\.(?:com|org|net)|example|test|invalid)$", re.I
)
# A `.env` value that is one quoted string, with nothing but a comment after it.
_QUOTED = re.compile(r'(?:"((?:\\.|[^"\\])*)"' r"|'((?:\\.|[^'\\])*)')\s*(?:#.*)?")
# Control characters and undecodable bytes.
_UNPRINTABLE = re.compile("[\x00-\x08\x0e-\x1f\x7f\ufffd]")
# Folders of installed packages, whose `.env` files are not this project's.
_INSTALLED = {".git", "node_modules", "site-packages", ".venv", "venv", ".tox", ".nox"}
# `.env` files that hold placeholders by convention.
_TEMPLATES = {".example", ".sample", ".template", ".dist"}
# Words that name a copy with nothing between them and `.env`, as in `prod.envbak`. Other letters
# there spell something else, as in `main.environment` or `proxy.envoy`.
_COPY_WORDS = "bak|bk|bck|bkp|bkup|backup|old|orig|original|sav|save|saved|copy|prev|new|tmp|temp"
# Words for where an app runs, as in `prod-env.local` or `env.production`.
_STAGE_WORDS = (
    "local|dev|development|prod|production|stage|staging|test|testing|qa|uat|ci|"
    "preview|sandbox|demo|live"
)
# `.env` and then more: a copy of an env file. What follows the match is what the copy is called,
# as `backup` is in `prod.env-backup` and `prod.envbackup`. Without the dot before it, `env` is in
# too many names (`set-env.sh`), so the very next ending has to be one of the words. A word for
# where an app runs counts when every ending does, as in `env.development.local`, with or without
# a copy word after them.
_COPY = re.compile(
    rf"\.env(?:(?=(?:{_COPY_WORDS})(?![a-z]))|(?![a-z])[^a-z0-9]*)"
    rf"|(?<![a-z])env\.(?=(?:{_COPY_WORDS})(?![a-z])"  # `prod-env.bak`, `env.backup`
    rf"|(?:{_STAGE_WORDS})(?![a-z])[^.]*(?:\.(?:{_STAGE_WORDS})(?![a-z])[^.]*)*"
    rf"(?:\.(?:{_COPY_WORDS})(?![a-z])|$))"
)
# One of these between dots, or as the last word, marks a copy as a template, as in
# `app.env.example.bak` or `app.env-local-example`.
_FILLED_LATER = {name.removeprefix(".") for name in _TEMPLATES} | set(
    "j2 jinja jinja2 tmpl tpl tftpl erb ctmpl".split()
)
# A copy's name that ends in one of these is source, documentation or encrypted.
_NOT_COPIES = set(
    "js jsx mjs cjs ts tsx mts cts map py pyi go rs rb java kt php cs swift vue svelte "
    "svg html md mdx rst enc encrypted sops gpg asc age".split()
)
_IMAGES = {".png", ".jpg", ".jpeg", ".webp"}
_MOVING = {".gif", ".mp4", ".webm"}
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Expected in commit and tag messages, where every co-author line carries a name and address.
_IDENTITY = {"os username", "git user.name", "git user.email"}
# A value of 2 or 3 characters is too common to look for anywhere in the text. A name is
# looked for as a whole word, and a `.env` value only next to its key.
_SHORT = 4
_SETTING = ".env setting"  # a blocklist value of the form KEY=value
_SWITCHES = {"on", "off", "no", "yes"}  # nothing to leak
# What may stand between a key and its value, on one line.
_ASSIGNED = (
    r"[\"'\]\)\\]*[ \t]*"  # the rest of `env["KEY"]`, `getenv("KEY")` or `\"KEY\"`
    r"(?::[ \t]*\w+[ \t]*=|:[=-]?|=|\|\||\?\?|\bor\b|,(?=[ \t]*[\"']))"
    r"[ \t]*[\\\"']*"
)
# Object ids and the author's identity, which every commit and tag carries.
_HEADER = re.compile(
    r"^ ?(?:(?:tree|parent|object) [0-9a-f]{40,64}|(?:author|committer|tagger) [^\n]*"
    r" <[^<>\n]*> \d+ [+-]\d{4})$",
    re.M,
)
_HOOK = """#!/bin/sh
# Leak gate. Installed by: python3 scripts/demo/leak_scan.py --install-hook
exec python3 "$(git rev-parse --show-toplevel)/scripts/demo/leak_scan.py" --pre-push "$@"
"""


def _git(*args: str, ok: tuple[int, ...] = (0,), data: bytes | None = None) -> bytes:
    if not shutil.which("git"):
        raise RuntimeError("git is not installed")
    result = subprocess.run(
        [
            "git",
            "--no-pager",
            "--no-replace-objects",  # a push sends the originals
            "-c",
            "core.quotepath=off",
            *args,
        ],
        cwd=REPO,
        capture_output=True,
        input=data,
        timeout=120,
    )
    if result.returncode not in ok:
        raise RuntimeError(f"git {args[0]} failed")
    return result.stdout


def _setting(*args: str) -> str:
    return _git("config", *args, ok=(0, 1)).decode("utf-8", "replace").strip()


def find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
    except ImportError:
        return None
    return imageio_ffmpeg.get_ffmpeg_exe()


def _username() -> str:
    return os.environ.get("USER") or os.environ.get("USERNAME") or getpass.getuser()


def _long_enough(value: str, category: str) -> bool:
    """Shorter values would be found in nearly any file."""
    return len(value.strip()) >= (_SHORT if category == "path above repo" else 2)


def build_blocklist() -> dict[str, str]:
    """Return {value: category} for this machine. Never write this to disk."""
    home = str(Path.home())
    name = _setting("user.name")
    computer = ""
    if shutil.which("scutil"):
        computer = subprocess.run(
            ["scutil", "--get", "ComputerName"],
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout.strip()
    found = [
        ("os username", _username()),
        ("home directory", home),
        ("hostname", socket.gethostname()),
        ("hostname", socket.gethostname().split(".")[0]),
        ("hostname", platform.node().split(".")[0]),
        ("hostname", computer),
        ("path above repo", str(REPO.parent)),
        ("path above repo", f"{REPO.parent.name}/{REPO.name}"),
        (
            "path above repo",
            REPO.parent.parent.name if REPO.parent.parent != Path.home() else "",
        ),
        ("git user.name", name),
        ("git user.name", name.replace(" ", "")),
        ("git user.email", _setting("user.email")),
    ]
    for env_file in _env_files():
        try:  # stat() raises where is_file() may only answer False (Python 3.14)
            if not stat.S_ISREG(env_file.stat().st_mode):
                continue  # a socket, a pipe
            data = env_file.read_bytes()
        except FileNotFoundError:  # a broken link
            continue
        except OSError:  # without its values the gate cannot say a push is clean
            raise RuntimeError(f"cannot read {env_file}") from None
        utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))  # byte order marks
        text = data.decode("utf-16" if utf16 else "utf-8-sig", "replace")
        template = env_file.suffix in _TEMPLATES  # its short values are placeholders
        binary = "\0" in text  # a texture, say: read only the lines that look like text
        for line in text.splitlines():
            if binary and _UNPRINTABLE.search(line):
                continue
            key = re.sub(r"^\s*export\s+", "", line.partition("=")[0]).strip()
            for value in _env_values(line):
                if len(value) >= _SHORT:
                    found.append((".env value", value))
                elif key and len(value.strip()) > 1 and not template:
                    if value.lower() not in _SWITCHES:
                        found.append((_SETTING, f"{key}={value}"))
    # One character, or blanks, would match nearly any text. A short path or folder above
    # the repository is an ordinary word such as "src".
    return {
        value: category
        for category, value in found
        if _long_enough(value, category)
    }


def _env_values(line: str) -> list[str]:
    """What one `.env` line may set, without its quotes or trailing comment."""
    key, sep, value = line.partition("=")
    if not sep or key.lstrip().startswith("#"):
        return []
    value = value.strip()
    quoted = _QUOTED.fullmatch(value)
    if quoted:
        double, single = quoted.groups()
        inner = single if double is None else double
        # A file can hold either the escaped form or the value itself.
        return [inner, re.sub(r"\\(.)", r"\1", inner)]
    bare = re.split(r"\s#", value)[0].strip()
    # Readers disagree about stray quotes, so keep each way one might take them.
    readings = [bare.strip("'\""), re.sub("['\"]", "", bare)]
    if value.startswith(("'", '"')):
        readings += [value[1:], value.strip("'\"")]
    return readings


def _unlisted(error: OSError) -> None:
    print(
        f"leak gate: could not list {error.filename}; a .env there was not read",
        file=sys.stderr,
    )


def _is_env_file(name: str, top: bool) -> bool:
    """`.env*`, `*.env` and copies of them, less templates and what only sounds like one."""
    name = name.lower().rstrip("~")  # `PROD.ENV` and a backup `prod.env~` hold secrets too
    if name.startswith(".env"):
        # A top folder's `.env.example` is read all the same, as it always has been.
        return top or Path(name).suffix not in _TEMPLATES
    if name.endswith(".env"):
        kind = re.split(r"[._-]", name.removesuffix(".env"))[-1]
        return f".{kind}" not in _TEMPLATES  # `example.env`, `app.sample.env`
    # `prod.env.local`, `prod.env-backup`, `prod.env copy`: a copy can have any ending.
    copy = _COPY.search(name)
    if not copy:  # `main.environment.md` is something else
        return False
    called = name[copy.end() :]
    parts = called.split(".")
    marks = parts + re.findall(r"[a-z0-9]+", called)[-1:]
    return _FILLED_LATER.isdisjoint(marks) and parts[-1] not in _NOT_COPIES


def _env_files() -> list[Path]:
    """Env files in every folder of every worktree: an untracked one is in only one of them."""
    listed = _git("worktree", "list", "--porcelain").decode("utf-8", "replace")
    roots = {REPO} | {
        Path(line.removeprefix("worktree "))
        for line in listed.splitlines()
        if line.startswith("worktree ")
    }
    found: set[Path] = set()
    for root in roots:
        for folder, folders, files in os.walk(root, onerror=_unlisted):
            folders[:] = [name for name in folders if name not in _INSTALLED]
            top = Path(folder) == root
            found |= {Path(folder, name) for name in files if _is_env_file(name, top)}
    return sorted(found)


def _found(value: str, category: str, text: str, folded: str) -> bool:
    if category == _SETTING:
        key, _, short = value.partition("=")
        if key not in text:  # the key keeps its case: `PIN` is not every variable `pin`
            return False
        # The end guard keeps `30` from matching `30.5`, and `dev` from `dev-container`.
        end = r"(?!\w|[.-]\w)"
        pattern = rf"(?<!\w){re.escape(key)}{_ASSIGNED}(?i:{re.escape(short)}){end}"
        return re.search(pattern, text) is not None
    if len(value) >= _SHORT:
        return value.casefold() in folded  # not lower(): `SS` has to match `ß`
    word = rf"(?<![^\W_]){re.escape(value.casefold())}(?![^\W_])"  # `_` ends a word too
    return re.search(word, folded) is not None


def _identifiers(text: str, blocklist: dict[str, str]) -> set[str]:
    folded = text.casefold()
    return {
        category
        for value, category in blocklist.items()
        if _found(value, category, text, folded)
    }


def scan_text(text: str, blocklist: dict[str, str]) -> set[str]:
    hits = _identifiers(text, blocklist)
    hits |= {
        category for category, pattern in _PATTERNS.items() if re.search(pattern, text)
    }
    if any(not _RESERVED.search(match.group(1)) for match in _EMAIL.finditer(text)):
        hits.add("non-reserved email")
    return hits


def _png_has_extra_data(data: bytes) -> bool:
    """Text, EXIF and compressed chunks hide from a byte search, so only pixel chunks pass."""
    if not data.startswith(_PNG_SIGNATURE):
        return True
    position = len(_PNG_SIGNATURE)
    while position + 8 <= len(data):
        length = int.from_bytes(data[position : position + 4], "big")
        kind = data[position + 4 : position + 8]
        if kind not in (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"):
            return True
        position += 12 + length
        if kind == b"IEND":
            return position != len(data)  # nothing may trail the image
    return True


def scan_bytes(data: bytes, blocklist: dict[str, str], suffix: str) -> set[str]:
    suffix = suffix.lower()
    if b"\x00" not in data:
        try:
            return scan_text(data.decode("utf-8"), blocklist)
        except UnicodeDecodeError:
            pass
    # Compressed bytes spell short words by chance, so only long values are searched for.
    # Other binary files are reported whatever they hold; a short value in the metadata of
    # a picture or video is missed.
    long = {
        value: category
        for value, category in blocklist.items()
        if len(value) >= _SHORT and category != _SETTING
    }
    runs = [run.decode("ascii") for run in re.findall(rb"[\x20-\x7e]{8,}", data)]
    hits = scan_text("\n".join(runs), long)
    lowered = data.lower()
    for value, category in long.items():
        if any(
            value.lower().encode(encoding) in lowered
            for encoding in ("utf-8", "utf-16-le")
        ):
            hits.add(category)
    if suffix == ".png":
        if _png_has_extra_data(data):
            hits.add("png metadata or trailing data")
    elif suffix not in _IMAGES | _MOVING:
        hits.add("binary file the gate cannot read")
    return hits


def publish_files() -> list[Path]:
    """Everything that would be published: the demo set plus any untracked file."""
    files = {REPO / "README.md"}
    for root in (REPO / "docs", REPO / "scripts" / "demo"):
        files |= {p for p in root.rglob("*") if p.is_symlink() or p.is_file()}
    untracked = _git("ls-files", "--others", "--exclude-standard", "-z").decode(
        "utf-8", "replace"
    )
    files |= {REPO / name for name in untracked.split("\0") if name}
    return sorted(p for p in files if "__pycache__" not in p.parts)


def _changes() -> Iterator[tuple[str, list[str]]]:
    """(label, diff arguments) for unstaged, staged and unpushed changes."""
    yield "uncommitted change", ["diff", "HEAD"]
    yield "staged change", ["diff", "--cached"]
    commits = ["HEAD"]
    for upstream in ("@{upstream}", "origin/HEAD", "origin/main"):
        if _git("rev-parse", "--verify", "-q", upstream, ok=(0, 1, 128)):
            commits = [f"{upstream}..HEAD"]
            break
    for line in _git("rev-list", "--parents", *commits).decode().splitlines():
        sha, *parents = line.split()
        yield f"unpushed commit {sha[:7]}", _commit_diff(sha, parents)


def _commit_diff(sha: str, parents: list[str]) -> list[str]:
    how = ["--root", sha]
    if len(parents) == 2:
        # A merge shows no diff by default. This one holds what the merge itself changed,
        # not what either side already had.
        how = ["--remerge-diff", sha]
    elif len(parents) > 2:
        how = [parents[0], sha]  # no remerge for an octopus: report more, not less
    return ["diff-tree", "-r", "--no-commit-id", *how]


def _changed(args: list[str], plain: list[str]) -> Iterator[tuple[str, str, str]]:
    """(path, new mode, new blob id) of every added, modified or retyped file.

    The blob id is all zeros when the file on disk differs from what git has stored.
    """
    raw = _git(*args, "--raw", "-z", "--no-abbrev", "--diff-filter=AMT", *plain).decode(
        "utf-8", "replace"
    )
    fields = raw.split("\0")
    for meta, name in zip(fields[::2], fields[1::2]):
        _, mode, _, blob, _ = meta.split()
        yield name, mode, blob


def scan_changes(
    blocklist: dict[str, str],
    pictures: dict[bytes, str],
    changes: Iterable[tuple[str, list[str]]] | None = None,
) -> set[str]:
    """Scan added text and changed binaries. Changed pictures are collected for OCR."""
    findings: set[str] = set()
    # Color codes would hide the leading "+" of every added line.
    plain = ["--no-color", "--no-ext-diff", "--no-textconv", "--no-renames"]
    for label, args in _changes() if changes is None else changes:
        patch = _git(*args, "-p", "--unified=0", *plain)
        # Only added lines: removed and context lines are already in the repository.
        added = b"\n".join(
            line[1:] for line in patch.split(b"\n") if line.startswith(b"+")
        )
        findings |= {
            f"{label}: {hit}"
            for hit in scan_text(added.decode("utf-8", "replace"), blocklist)
        }
        stats = _git(*args, "--numstat", "-z", "--diff-filter=AMT", *plain).decode(
            "utf-8", "replace"
        )
        shown_as_binary = {
            entry[4:] for entry in stats.split("\0") if entry.startswith("-\t-\t")
        }
        for name, mode, blob in _changed(args, plain):
            findings |= {
                f"{label}: {hit} in a file name" for hit in scan_text(name, blocklist)
            }
            if mode == "160000":
                continue  # a submodule's content is not pushed
            path = REPO / name
            if blob.strip("0"):
                data = _git("cat-file", "blob", blob)
            elif path.is_symlink():
                data = os.fsencode(os.readlink(path))
            else:
                data = path.read_bytes()
            if mode == "120000" and b"\0" not in data:
                # A link's content is its target. Search it here: git can leave it out of
                # the diff, and the path's suffix says nothing about it.
                findings |= {
                    f"{label} {name}: {hit}" for hit in scan_bytes(data, blocklist, "")
                }
                continue
            # Look at the bytes too: a `diff` attribute can make git show a binary as text.
            if b"\0" not in data and name not in shown_as_binary:
                continue  # text, already covered by the added lines
            findings |= {
                f"{label} {name}: {hit}"
                for hit in scan_bytes(data, blocklist, Path(name).suffix)
            }
            if Path(name).suffix.lower() in _IMAGES | _MOVING:
                pictures.setdefault(data, f"{label} {name}")
    return findings


def _ocr(image: Path) -> str:
    result = subprocess.run(
        ["tesseract", str(image), "stdout"],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return result.stdout


def _frames(path: Path, out: Path) -> list[Path]:
    """One frame per second of a GIF or video."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg is not installed")
    out.mkdir()
    subprocess.run(
        [
            ffmpeg,
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-vf",
            "fps=1",
            str(out / "f%04d.png"),
        ],
        check=True,
        capture_output=True,
        timeout=300,
    )
    frames = sorted(out.glob("*.png"))
    if not frames:
        raise RuntimeError("no frames were decoded")
    return frames


def scan_pictures(
    files: list[Path], blocklist: dict[str, str], changed: dict[bytes, str]
) -> tuple[set[str], int]:
    """OCR the pictures in `files`, plus any changed version that differs from all of them."""
    findings: set[str] = set()
    count = 0
    targets = [
        (str(path.relative_to(REPO)), path)
        for path in files
        if not path.is_symlink() and path.suffix.lower() in _IMAGES | _MOVING
    ]
    on_disk = {path.read_bytes() for _, path in targets}
    with tempfile.TemporaryDirectory(prefix="platform-demo-ocr-") as temp:
        for number, (data, label) in enumerate(changed.items()):
            if data not in on_disk:
                copy = Path(temp) / f"changed{number}{Path(label).suffix}"
                copy.write_bytes(data)
                targets.append((label, copy))
        for index, (where, path) in enumerate(targets):
            suffix = path.suffix.lower()
            try:
                if not shutil.which("tesseract"):
                    raise RuntimeError("tesseract is not installed")
                for frame in (
                    [path]
                    if suffix in _IMAGES
                    else _frames(path, Path(temp) / str(index))
                ):
                    text = _ocr(frame)
                    count += 1
                    # Joining the lines catches an identifier that wrapped on screen.
                    hits = scan_text(text, blocklist) | _identifiers(
                        text.replace("\n", ""), blocklist
                    )
                    findings |= {f"{where} (OCR): {hit}" for hit in hits}
            except RuntimeError as exc:
                findings.add(f"{where}: not read, {exc}")
            except (OSError, subprocess.SubprocessError):
                findings.add(f"{where}: not read, OCR failed")
    return findings, count


def gate(blocklist: dict[str, str]) -> tuple[list[str], dict[str, int]]:
    """Scan everything publishable. Returns (findings, counts of what was scanned)."""
    findings: set[str] = set()
    counts = {"files": 0, "ocr images": 0}
    changed: dict[bytes, str] = {}
    try:
        files = publish_files()
        findings |= scan_changes(blocklist, changed)
    except RuntimeError as exc:
        return [f"nothing scanned: {exc}"], counts
    for path in files:
        where = path.relative_to(REPO)
        hits = scan_text(str(where), blocklist)
        if path.is_symlink():
            hits.add("symlink, not followed")
        else:
            hits |= scan_bytes(path.read_bytes(), blocklist, path.suffix)
        findings |= {f"{where}: {hit}" for hit in hits}
    picture_findings, counts["ocr images"] = scan_pictures(files, blocklist, changed)
    counts["files"] = len(files)
    return sorted(findings | picture_findings), counts


def _scan_published(where: str, text: str, blocklist: dict[str, str]) -> set[str]:
    """Scan a ref name, commit or tag, where the author's own name is expected."""
    known = {v: c for v, c in blocklist.items() if c not in _IDENTITY}
    hits = scan_text(text, known) - {"non-reserved email"}
    return {f"{where}: {hit}" for hit in hits}


def _without_headers(data: bytes) -> str:
    """A raw commit or tag, less the id and identity lines above its message."""
    head, blank, message = data.decode("utf-8", "replace").partition("\n\n")
    return _HEADER.sub("", head) + blank + message


def _remote_has(name: str, url: str) -> list[str]:
    """What the pushed-to repository holds, or nothing if we cannot be sure to ask that one.

    `url` has been through git's URL rewriting once, so asking by URL could rewrite it again.
    The name is tried first because it carries the remote's own connection settings.
    """
    try:
        for target in (name, url):
            found = _git("ls-remote", "--get-url", "--", target)
            if found.decode("utf-8", "replace").strip() == url:
                listed = _git("ls-remote", "--", target).decode("utf-8", "replace")
                return [line.split("\t")[0] for line in listed.splitlines()]
    except RuntimeError:
        pass  # leaving nothing out only means that more is scanned
    return []


def gate_push(
    name: str, url: str, lines: list[str], blocklist: dict[str, str]
) -> tuple[list[str], dict[str, int]]:
    """Scan what one push sends. The arguments are what git gives a pre-push hook."""
    findings: set[str] = set()
    pictures: dict[bytes, str] = {}
    counts = {"commits": 0, "ocr images": 0}
    tips: list[str] = []
    held: list[str] = []  # what the remote reports having
    try:
        for line in lines:
            # From the right: the local side is what was typed, and may hold spaces.
            _, tip, ref, theirs = line.rsplit(" ", 3)
            if theirs.strip("0"):
                held.append(theirs)  # reported by the connection doing the push
            if not tip.strip("0"):
                continue  # deleting a ref sends nothing
            # A branch name can have a `home` segment without being anyone's home folder.
            findings |= _scan_published("ref name", ref, blocklist) - {
                "ref name: home path"
            }
            kind = _git("cat-file", "-t", tip).strip()
            while kind == b"tag":
                # The whole object: its stored name need not match the ref.
                raw = _git("cat-file", "tag", tip)
                body = _without_headers(raw)
                findings |= _scan_published(f"tag message {tip[:7]}", body, blocklist)
                tip = raw.split()[1].decode("ascii")  # "object <sha>"
                kind = _git("cat-file", "-t", tip).strip()
            if kind == b"commit":
                tips.append(tip)
            else:
                findings.add(
                    f"tag {tip[:7]}: a file or tree, which the gate cannot scan"
                )
        commits: dict[str, list[str]] = {}  # sha: parents
        if tips:
            # Objects the remote reports but this clone lacks are ignored: more is scanned.
            revs = tips + [f"^{sha}" for sha in held + _remote_has(name, url)]
            rows = _git(
                "rev-list",
                "--parents",
                "--ignore-missing",
                "--stdin",
                data="\n".join(revs).encode(),
            )
            for row in rows.decode().splitlines():
                sha, *parents = row.split()
                commits[sha] = parents
        for sha in commits:
            # The raw object. A formatted message can be re-encoded out of recognition,
            # and leaves out headers such as a merged tag's message.
            body = _without_headers(_git("cat-file", "commit", sha))
            findings |= _scan_published(f"commit message {sha[:7]}", body, blocklist)
        changes = [
            (f"pushed commit {sha[:7]}", _commit_diff(sha, parents))
            for sha, parents in commits.items()
        ]
        findings |= scan_changes(blocklist, pictures, changes)
    except (RuntimeError, ValueError, IndexError) as exc:
        return [f"nothing scanned: {exc}"], counts
    picture_findings, counts["ocr images"] = scan_pictures([], blocklist, pictures)
    counts["commits"] = len(commits)
    return sorted(findings | picture_findings), counts


def install_hook() -> Path:
    """Make git run the gate before every push from this clone."""
    if _setting("core.hooksPath"):
        raise RuntimeError(
            "core.hooksPath is set; add the gate to the hooks there by hand"
        )
    hook = REPO / _git("rev-parse", "--git-path", "hooks/pre-push").decode().strip()
    if hook.exists() and hook.read_bytes() != _HOOK.encode():
        raise RuntimeError(f"{hook} already exists and was not written by the gate")
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_bytes(_HOOK.encode())
    hook.chmod(0o755)
    return hook


def _chunk(kind: bytes, body: bytes) -> bytes:
    return (
        struct.pack(">I", len(body))
        + kind
        + body
        + struct.pack(">I", zlib.crc32(kind + body))
    )


def self_test() -> None:
    global REPO
    blocklist = build_blocklist()
    # Checked by value: one text can be two identifiers, such as a git name that is also the
    # login name, and the blocklist keeps one label for it.
    needed = [
        ("os username", _username()),
        ("home directory", str(Path.home())),
        ("path above repo", str(REPO.parent)),
    ]
    missing = [
        category
        for category, value in needed
        # Its own limits, so that a fault in `_long_enough` cannot excuse itself.
        if len(value) >= (4 if category == "path above repo" else 2)
        and value not in blocklist
    ]
    assert not missing, missing  # labels only: the values are private
    for value, category in blocklist.items():
        sample = value.upper()
        # A setting is matched with its key as written. A dotless `ı` upper-cases to `I`, which
        # is another letter, so there is no upper-cased copy to look for.
        if category == _SETTING or sample.casefold() != value.casefold():
            sample = value
        assert category in scan_text(f"before {sample} after", blocklist), category

    home = "/Users/" + "somebody"
    planted = [  # assembled from parts so this file does not trip the gate
        ("api key (sk-)", "sk-" + "a1b2c3d4e5f6"),
        ("stripe key", "sk_" + "live_" + "A" * 24),
        ("github token", "ghp_" + "A" * 36),
        ("github token", "github_" + "pat_" + "A" * 30),
        ("hugging face token", "hf" + "_" + "A" * 30),
        ("slack token", "xox" + "b-123456789012-abcdef"),
        ("google api key", "AI" + "za" + "B" * 35),
        ("aws access key", "AKIA" + "ABCDEFGH" * 2),
        ("bearer token", "Bearer " + "abc123def456ghi789"),
        ("jwt", ".".join(["eyJ" + "hbGciOi", "eyJzdWIi", "c2lnbmF0"])),
        ("private key", "-----BEGIN " + "RSA PRIVATE KEY-----"),
        ("private ip", "10." + "1.2.3"),
        ("private ip", "server is " + "192." + "168.1.5."),
        ("private ip", "100." + "101.2.3"),
        ("private ip", "169." + "254.7.9"),
        ("private ipv6", "fd12:" + "3456::1"),
        ("private ipv6", "fe80:" + ":1ff:fe23"),
        ("home path", home),
        ("home path", "C:" + "\\\\" + "Users" + "\\\\" + "someone"),
        ("non-reserved email", "someone@" + "company.io"),
    ]
    for category, sample in planted:
        assert category in scan_text(f"x {sample} y", {}), category
    clean = (
        "task-1 risk-based 10.0.1 203.0.113.10. 12:30:00 std::vector "
        "alex@example.com jordan@acme.example demo@platform:/workspace$"
    )
    assert not scan_text(clean, {}), scan_text(clean, {})

    header = _PNG_SIGNATURE + _chunk(
        b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    )
    pixels = _chunk(b"IDAT", zlib.compress(b"\x00\xff\xff\xff")) + _chunk(b"IEND", b"")
    hidden = _chunk(b"zTXt", b"c\x00\x00" + zlib.compress(home.encode()))
    assert not scan_bytes(header + pixels, {}, ".png")
    assert scan_bytes(header + hidden + pixels, {}, ".png")
    assert scan_bytes(header + pixels + b"trailing", {}, ".PNG")
    assert scan_bytes(zlib.compress(home.encode()), {}, ".gz")
    assert scan_bytes(home.encode("utf-16-le"), {}, ".txt")
    secret = {"hunter2-secret": ".env value"}
    assert ".env value" in scan_bytes(
        b"\xff\xfe\x00" + "hunter2-secret".encode("utf-16-le"), secret, ".gif"
    )

    def run(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(REPO), *args], check=True, capture_output=True, timeout=60
        )

    def write(name: str, text: str) -> None:
        (REPO / name).parent.mkdir(parents=True, exist_ok=True)
        (REPO / name).write_text(text, encoding="utf-8")

    def fresh(root: str, name: str) -> None:
        global REPO
        REPO = Path(root) / name
        write("README.md", "clean\n")
        write("src/app.py", "x = 1\n")
        run("init", "-q", "-b", "main")
        run("config", "user.name", "Demo Person")
        run("config", "user.email", "demo@example.com")
        run("add", "-A")
        run("commit", "-qm", "base")
        run("update-ref", "refs/remotes/origin/main", "HEAD")

    def staged_then_reverted() -> None:
        write("src/app.py", home)
        run("add", "src/app.py")
        write("src/app.py", "x = 1\n")

    def committed_then_removed() -> None:
        write("src/app.py", home)
        run("commit", "-qam", "add")
        write("src/app.py", "x = 1\n")
        run("commit", "-qam", "remove")

    cases = {
        "staged then reverted": staged_then_reverted,
        "committed and removed, not pushed": committed_then_removed,
        "untracked outside docs": lambda: write("notes.txt", home),
        "leak in a file name": lambda: write("docs/" + "10." + "1.2.3.md", "x"),
        "symlink": lambda: (REPO / "link").symlink_to(home),
        "picture that cannot be read": lambda: write("docs/broken.gif", "GIF89a"),
    }
    original, which = REPO, shutil.which
    # A git hook exports GIT_DIR and friends, which would override `git -C <temp repo>`.
    inherited = {
        name: os.environ.pop(name)
        for name in _git("rev-parse", "--local-env-vars").decode().split()
        if name in os.environ
    }
    try:
        with tempfile.TemporaryDirectory(prefix="platform-demo-selftest-") as temp:
            fresh(temp, "clean")
            assert not gate({})[0], gate({})[0]
            for index, (label, plant) in enumerate(cases.items()):
                fresh(temp, f"case{index}")
                plant()
                assert gate({})[0], label
            for tool in ("git", "tesseract"):
                fresh(temp, f"without-{tool}")
                (REPO / "docs").mkdir()
                (REPO / "docs" / "a.png").write_bytes(header + pixels)
                shutil.which = lambda name, missing=tool: (
                    None if name == missing else which(name)
                )
                assert gate({})[0], f"reports clean without {tool}"
                shutil.which = which
    finally:
        REPO, shutil.which = original, which
        os.environ.update(inherited)
    print(
        f"self-test passed: {len(planted)} planted patterns, {len(blocklist)} local identifiers, "
        f"binary files, {len(cases)} git and file cases, missing tools"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--install-hook", action="store_true")
    parser.add_argument(
        "--pre-push", nargs=2, metavar=("REMOTE", "URL"), help="run as the git hook"
    )
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return 0
    if args.install_hook:
        try:
            print(f"hook installed at {install_hook()}")
        except RuntimeError as exc:
            print(f"not installed: {exc}", file=sys.stderr)
            return 1
        return 0
    if args.pre_push:
        # Only "\n" ends a line: a revision typed with other separators stays whole.
        lines = [line for line in sys.stdin.read().split("\n") if line]
        name, url = args.pre_push
        try:
            findings, counts = gate_push(name, url, lines, build_blocklist())
        except RuntimeError as exc:  # git failed while identifiers were being collected
            findings, counts = (
                [f"nothing scanned: {exc}"],
                {"commits": 0, "ocr images": 0},
            )
        for finding in findings:
            print(f"LEAK {finding}")
        print(
            f"leak gate: scanned {counts['commits']} pushed commits, "
            f"{counts['ocr images']} OCR frames: {len(findings)} findings"
        )
        if findings:
            print(
                "leak gate: push blocked. If a finding is in history the remote already "
                "has, run `git fetch` and push again.",
                file=sys.stderr,
            )
        return 1 if findings else 0
    findings, counts = gate(build_blocklist())
    for finding in findings:
        print(f"LEAK {finding}")
    print(
        f"scanned {counts['files']} files, staged, modified and unpushed changes, "
        f"{counts['ocr images']} OCR frames: {len(findings)} findings"
    )
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
