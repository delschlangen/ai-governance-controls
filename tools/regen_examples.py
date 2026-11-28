#!/usr/bin/env python3
"""
regen_examples.py - regenerate the example outputs in examples/.

Writes, with SOURCE_DATE_EPOCH fixed to 2026-11-28T00:00:00Z and every path
written relative to the repository root:
  examples/report.md            main.py evaluate -f markdown  (src/sample_system_profile.json)
  examples/report.json          main.py report -f json        (src/sample_system_profile.json)
  examples/classification.json  main.py classify -f json      (examples/profiles/cv-screening.json)

Usage:
  python tools/regen_examples.py           write the files that changed
  python tools/regen_examples.py --check   exit 1 if a file is out of date

Exit codes: 0 ok, 1 an example is out of date (--check), 2 usage error,
4 input error, 5 internal error.
"""

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

import evaluate_profile  # noqa: E402
import main as cli  # noqa: E402
import risk_tier  # noqa: E402
from catalog import info, run_cli, setup_streams, write_atomic  # noqa: E402

SOURCE_DATE_EPOCH = "1795824000"  # 2026-11-28T00:00:00Z
SAMPLE = "src/sample_system_profile.json"
CV_SCREENING = "examples/profiles/cv-screening.json"

# (output path relative to the repo, command module function, CLI arguments)
EXAMPLES = [
    ("examples/report.md", "evaluate", ["evaluate", "-p", SAMPLE, "-f", "markdown"]),
    ("examples/report.json", "report", ["report", "-p", SAMPLE, "-f", "json"]),
    ("examples/classification.json", "classify", ["classify", "-p", CV_SCREENING, "-f", "json"]),
]

GENERATORS = {
    "evaluate": evaluate_profile.generate,
    "report": cli.generate_report,
    "classify": risk_tier.generate,
}


def outputs() -> List[Tuple[Path, str]]:
    """Generate every example in-process, from the repository root."""
    previous_cwd = os.getcwd()
    previous_epoch = os.environ.get("SOURCE_DATE_EPOCH")
    os.environ["SOURCE_DATE_EPOCH"] = SOURCE_DATE_EPOCH
    os.chdir(REPO)
    try:
        parser = cli.build_parser()
        results = []
        for target, command, argv in EXAMPLES:
            args = parser.parse_args(argv)
            outcome = GENERATORS[command](args)
            results.append((REPO / target, outcome.document))
        return results
    finally:
        os.chdir(previous_cwd)
        if previous_epoch is None:
            os.environ.pop("SOURCE_DATE_EPOCH", None)
        else:
            os.environ["SOURCE_DATE_EPOCH"] = previous_epoch


def current_text(path: Path) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", newline="") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def run(args: argparse.Namespace) -> int:
    stale = []
    for path, text in outputs():
        name = path.relative_to(REPO).as_posix()
        if current_text(path) == text:
            info(f"{name} is up to date", args.quiet)
            continue
        if args.check:
            stale.append(name)
            continue
        write_atomic(path, text)
        info(f"Wrote {name}", args.quiet)
    for name in stale:
        print(f"error: {name} is out of date; run python tools/regen_examples.py", file=sys.stderr)
    return 1 if stale else 0


def main(argv: Optional[List[str]] = None) -> int:
    setup_streams()
    parser = argparse.ArgumentParser(description="Regenerate examples/report.md, examples/report.json and "
                                                 "examples/classification.json.")
    parser.add_argument("--check", action="store_true",
                        help="do not write; exit 1 if an example differs from what would be written")
    parser.add_argument("-q", "--quiet", action="store_true", help="suppress informational messages")
    return run_cli(run, parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
