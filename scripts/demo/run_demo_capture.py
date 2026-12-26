"""Capture the demo: real CLI runs on synthetic tasks, rendered and recorded headlessly.

Everything runs in a temporary directory. No server is started and no network is used.
Outputs go to docs/demo/. Needs Playwright with Chromium, Pillow, pytest and ffmpeg.

    python -m pip install -r scripts/demo/requirements.txt
    python -m playwright install chromium
    python scripts/demo/run_demo_capture.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

from PIL import Image  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

import leak_scan  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = REPO / "docs" / "demo"
SIZE = {"width": 1280, "height": 720}
LIMITS = {".gif": 8_000_000, ".mp4": 10_000_000}


def environment() -> dict[str, str]:
    """A minimal environment: nothing from the caller's shell or .env reaches the demo."""
    keep = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")
        if key in os.environ
    }
    return {
        **keep,
        "PYTHONPATH": str(REPO / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "PYTHONUTF8": "1",
        "CI": "1",
        "COLUMNS": "56",
    }


def execute(
    args: list[str],
    cwd: Path,
    expect: int = 0,
    contains: str = "",
    isolation: tuple[str, ...] = (),
    timeout: int = 300,
) -> dict[str, Any]:
    """Run `python <args>` for real and fail the capture if it does not behave as scripted.

    `isolation` flags keep the run inside the sandbox and are left out of the shown command.
    """
    result = subprocess.run(
        [sys.executable, *args, *isolation],
        cwd=cwd,
        env=environment(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
    output = result.stdout
    for local in (os.path.realpath(cwd), str(cwd), str(REPO)):
        output = output.replace(local, ".")
    if result.returncode != expect or contains not in output:
        raise SystemExit(
            f"demo step {args} returned {result.returncode}, expected {expect}:\n{output}"
        )
    return {
        "command": "python " + " ".join(args),
        "output": output.rstrip().splitlines(),
        "exit": expect,
    }


def plan(
    cwd: Path, tasks: str, out: str, expect: int = 0, contains: str = ""
) -> dict[str, Any]:
    return execute(
        ["-m", "tea", "plan", "--tasks", tasks, "--out", out], cwd, expect, contains
    )


def fixed_state(path: Path) -> str:
    state = json.loads(path.read_text(encoding="utf-8"))
    state["run_id"] = "00000000-0000-4000-8000-000000000000"
    state["generated_at"] = "2030-01-01T09:00:00+00:00"
    return json.dumps(state, indent=2)


def storyboard(work: Path) -> list[dict[str, Any]]:
    for fixture in (HERE / "fixtures").glob("*.json"):
        shutil.copy(fixture, work / fixture.name)

    def read(name: str) -> str:
        return (work / name).read_text(encoding="utf-8").rstrip()

    def scene(slug, title, subtitle, stops, steps, name, text, split=(1, 1), columns=0):
        return {
            "slug": slug,
            "title": title,
            "subtitle": subtitle,
            "stops": stops,
            "steps": steps,
            "file": {"name": name, "text": text, "columns": columns},
            "split": split,
        }

    scenes = [
        scene(
            "overview",
            "A task file goes in",
            "One command, standard library only, no model or network calls.",
            [0],
            [execute(["-m", "tea", "plan", "--help"], work, contains="--tasks")],
            "release-plan.json",
            read("release-plan.json"),
            split=(5, 6),
        )
    ]

    run = plan(work, "release-plan.json", "out")
    scenes.append(
        scene(
            "plan-a-release",
            "Dependencies first, then due dates",
            "A task with no due date goes ahead of dated tasks that are also ready.",
            [1, 2, 3],
            [run],
            "out/plan.md",
            read("out/plan.md"),
            split=(5, 6),
        )
    )
    scenes.append(
        scene(
            "state-json",
            "The same order, for machines",
            "run_id and generated_at are replaced with fixed values in this view.",
            [4],
            [],
            "out/state.json",
            fixed_state(work / "out" / "state.json"),
            columns=2,
        )
    )

    run = plan(work, "blocked-cycle.json", "cycle", contains="dependency cycle")
    scenes.append(
        scene(
            "dependency-cycle",
            "A cycle does not stop the plan",
            "Cycles and unknown dependencies give a best-effort order, and each dependency it breaks is listed.",
            [2, 3],
            [run],
            "cycle/plan.md",
            read("cycle/plan.md"),
            split=(6, 5),
        )
    )

    run = plan(work, "messy-input.json", "messy", contains="unknown field 'depends_on'")
    scenes.append(
        scene(
            "input-warnings",
            "Typos do not pass silently",
            "depends_on is not a field, so it is ignored and named. A repeated key is named too.",
            [1, 3],
            [run],
            "messy-input.json",
            read("messy-input.json"),
            split=(6, 5),
        )
    )

    (work / "keep").mkdir()
    shutil.copy(work / "release-plan.json", work / "keep" / "state.json")
    before = (work / "keep" / "state.json").read_bytes()
    steps = [
        plan(work, "bad-date.json", "rejected", 1, "due_date must be"),
        plan(work, "duplicate-id.json", "rejected", 1, "duplicate id"),
        plan(work, "keep/state.json", "keep", 1, "also an output file"),
    ]
    created = (work / "rejected").exists()
    unchanged = (work / "keep" / "state.json").read_bytes() == before
    if created or not unchanged:
        raise SystemExit("a rejected run changed files")
    scenes.append(
        scene(
            "fails-closed",
            "Rejected runs write nothing",
            "Bad input or an unsafe --out exits 1 with one line that says why.",
            [1],
            steps,
            "checked after the three runs",
            f"rejected/ exists: {created}\nkeep/state.json unchanged: {unchanged}",
            split=(3, 1),
        )
    )

    tests = execute(
        ["-m", "pytest", "-q"],
        REPO,
        contains=" passed",
        isolation=("-p", "no:cacheprovider", f"--basetemp={work / 'pytest'}"),
        # The gate's tests start git often: minutes on a Mac, longer on a busy one.
        timeout=1800,
    )
    tests["where"] = "/repo"  # the only step that runs outside the sandbox workspace
    produced = sorted(
        p for d in ("out", "cycle", "messy") for p in (work / d).iterdir()
    )
    listing = "\n".join(
        f"{p.relative_to(work).as_posix():<20}{p.stat().st_size:>6} bytes"
        for p in produced
    )
    scenes.append(
        scene(
            "verification",
            "Checked by the test suite",
            "The repository's tests, then the files this walkthrough wrote.",
            [0, 1, 2, 3, 4],
            [tests],
            "files written in this run",
            listing,
            split=(6, 5),
        )
    )
    return scenes


class Capture:
    def __init__(self, browser, html: str, blocklist: dict[str, str], stage: Path):
        self.browser, self.html, self.blocklist, self.stage = (
            browser,
            html,
            blocklist,
            stage,
        )

    def page(self, **options):
        context = self.browser.new_context(viewport=SIZE, **options)
        context.route(
            "**/*", lambda route: route.abort()
        )  # nothing may leave the machine
        page = context.new_page()
        page.set_content(self.html)
        return context, page

    def check(self, page, label: str) -> None:
        hits = leak_scan.scan_text(
            page.evaluate("document.body.innerText"), self.blocklist
        )
        if hits:
            raise SystemExit(f"leak in rendered text of {label}: {sorted(hits)}")
        overflow = page.evaluate("overflowing()")
        if overflow:
            raise SystemExit(f"text does not fit in {label}: {overflow}")

    def screenshots(self, scenes: list[dict[str, Any]]) -> None:
        context, page = self.page(device_scale_factor=2)
        for index, scene in enumerate(scenes):
            page.evaluate("i => show(i, false)", index)
            self.check(page, scene["slug"])
            path = self.stage / "screenshots" / f"{index + 1:02d}-{scene['slug']}.png"
            page.screenshot(path=path)
            with Image.open(path) as image:
                image.convert("RGB").save(
                    path, optimize=True
                )  # drops any metadata chunks
        context.close()

    def video(self, indexes: list[int], directory: Path) -> Path:
        context, page = self.page(
            record_video_dir=str(directory), record_video_size=SIZE
        )
        for index in indexes:
            page.evaluate("i => show(i, true)", index)
            self.check(page, f"video scene {index + 1}")
            page.wait_for_timeout(2600)
        video = page.video
        context.close()  # finishes the recording
        return Path(video.path())


def ffmpeg(*args: str) -> None:
    subprocess.run(
        [leak_scan.find_ffmpeg(), "-y", "-loglevel", "error", *args],
        check=True,
        timeout=600,
    )


def to_mp4(source: Path, target: Path) -> None:
    ffmpeg(
        "-ss",
        "0.3",
        "-i",
        str(source),
        "-c:v",
        "libx264",
        "-preset",
        "slow",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-an",
        "-map_metadata",
        "-1",
        "-metadata:s:v:0",
        "encoder=",
        "-movflags",
        "+faststart",
        "-fflags",
        "+bitexact",
        "-flags:v",
        "+bitexact",
        "-bsf:v",
        "filter_units=remove_types=6",
        str(target),  # drops x264's settings banner
    )


def to_gif(source: Path, target: Path) -> None:
    palette = (
        "fps=12,scale=960:-2:flags=lanczos,split[s0][s1];[s0]palettegen=stats_mode=diff[p];"
        "[s1][p]paletteuse=dither=bayer:bayer_scale=5"
    )
    ffmpeg(
        "-i",
        str(source),
        "-vf",
        palette,
        "-loop",
        "0",
        "-map_metadata",
        "-1",
        str(target),
    )


def publish(stage: Path) -> None:
    """Check sizes, then copy the finished set over docs/demo. Nothing else there is removed."""
    produced = sorted(p for p in stage.rglob("*") if p.is_file())
    for path in produced:
        size = path.stat().st_size
        if not 5_000 < size < LIMITS.get(path.suffix, 10_000_000):
            raise SystemExit(f"{path.name}: {size} bytes is outside the allowed range")
    for path in produced:
        target = OUT / path.relative_to(stage)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, target)
        print(f"{path.stat().st_size:>9,}  {target.relative_to(REPO)}")
    expected = {OUT / path.relative_to(stage) for path in produced}
    for other in sorted(p for p in OUT.rglob("*") if p.is_file() and p not in expected):
        print(
            f"note: {other.relative_to(REPO)} was not produced by this run; it was left in place"
        )


def main() -> int:
    if not leak_scan.find_ffmpeg():  # fail before doing any work
        raise SystemExit(
            "ffmpeg not found: install it, or `python -m pip install imageio-ffmpeg`"
        )
    blocklist = leak_scan.build_blocklist()
    with tempfile.TemporaryDirectory(prefix="platform-demo-") as temp:
        work = Path(temp) / "workspace"
        work.mkdir()
        stage = Path(temp) / "media"  # docs/demo is only touched once everything passed
        for name in ("screenshots", "gifs", "videos"):
            (stage / name).mkdir(parents=True)
        scenes = storyboard(work)
        leaks = leak_scan.scan_text(json.dumps(scenes, indent=1), blocklist)
        if leaks:
            raise SystemExit(f"leak in captured transcript: {sorted(leaks)}")
        html = (HERE / "harness.html").read_text(encoding="utf-8")
        html = html.replace("__SCENES__", json.dumps(scenes).replace("</", "<\\/"))

        clips = {  # name: scene indexes
            "01-hero-walkthrough": list(range(len(scenes))),
            "02-dependency-cycle": [3],
            "03-input-guardrails": [4, 5],
        }
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            capture = Capture(browser, html, blocklist, stage)
            capture.screenshots(scenes)
            for name, indexes in clips.items():
                webm = capture.video(indexes, Path(temp) / name)
                mp4 = Path(temp) / f"{name}.mp4"
                to_mp4(webm, mp4)
                to_gif(mp4, stage / "gifs" / f"{name}.gif")
                if name == "01-hero-walkthrough":
                    shutil.copy(mp4, stage / "videos" / f"{name}.mp4")
            browser.close()
        publish(stage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
