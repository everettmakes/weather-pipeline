"""Run the pipeline: extract -> silver -> quality checks -> gold.

Usage:
    uv run python src/run.py             # everything
    uv run python src/run.py extract     # API -> bronze only
    uv run python src/run.py transform   # silver -> checks -> gold

If the checks fail, gold is not rebuilt and the exit code is 1. When the
FAILURE_REPORT environment variable names a file, a Markdown summary of the
failure is written there (the GitHub Action puts it in an issue).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import extract
import gold
import silver
import summary
from quality import run_checks


def report_failure(title: str, lines: list[str]) -> None:
    text = f"### {title}\n\n" + "\n".join(f"- {line}" for line in lines) + "\n"
    print(text, file=sys.stderr)
    if path := os.environ.get("FAILURE_REPORT"):
        with Path(path).open("a") as f:
            f.write(text + "\n")


def run_extract() -> bool:
    try:
        extract.extract()
    except RuntimeError as e:
        report_failure("Extract failed", [str(e)])
        return False
    return True


def run_transform() -> bool:
    obs, fc = silver.main()
    failures = run_checks(obs, fc, extract.uk_today())
    if failures:
        lines = [f"**{name}:** {problem}" for name, problems in failures.items() for problem in problems]
        report_failure("Quality checks failed (gold not rebuilt)", lines)
        return False
    print("quality checks: all passed")
    gold.main()
    try:
        summary.main()  # falls back to a template sentence on API problems
    except Exception as e:  # the summary is a nice-to-have: never block the data
        print(f"summary: skipped ({type(e).__name__}: {e})", file=sys.stderr)
    return True


def main(argv: list[str]) -> int:
    stage = argv[0] if argv else "all"
    if stage == "extract":
        ok = run_extract()
    elif stage == "transform":
        ok = run_transform()
    elif stage == "all":
        ok = run_extract() and run_transform()
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
