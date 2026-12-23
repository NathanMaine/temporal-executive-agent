from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .loader import load_tasks
from .planner import dependency_warnings, output_paths, sequence_tasks, write_plan


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tea", description="Temporal Executive Agent")
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan_parser = subparsers.add_parser("plan", help="Generate a simple plan from tasks")
    plan_parser.add_argument("--tasks", required=True, type=Path, help="Path to tasks.json")
    plan_parser.add_argument("--out", default=Path("out"), type=Path, help="Output directory (default: out)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "plan":
        try:
            input_warnings: list[str] = []
            ordered = sequence_tasks(load_tasks(args.tasks, input_warnings))
            for path in output_paths(args.out):
                target = os.path.realpath(path)  # resolve exactly as the writer does
                if os.path.exists(target) and os.path.samefile(target, args.tasks):
                    print(f"tea: error: {args.tasks}: the task file is also an output file; use another --out", file=sys.stderr)
                    return 1
            state_path, plan_path = write_plan(ordered, args.out, input_warnings)
        except OSError as exc:  # message already names the path
            print(f"tea: error: {exc}", file=sys.stderr)
            return 1
        except (ValueError, RecursionError) as exc:  # bad JSON, bad encoding or invalid task
            print(f"tea: error: {args.tasks}: {exc}", file=sys.stderr)
            return 1
        for warning in [*input_warnings, *dependency_warnings(ordered)]:
            print(f"tea: warning: {warning}", file=sys.stderr)
        print(f"State written to {state_path}")
        print(f"Plan written to {plan_path}")
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
