"""CLI entrypoint: python -m benchmarks.race_replay --scale ci"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
for path in (str(ROOT), str(SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

from benchmarks.race_replay.driver import format_report, run_suite
from benchmarks.race_replay.scenarios import SCALE_PROFILES


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the race replay SLA suite")
    parser.add_argument("--scale", choices=sorted(SCALE_PROFILES), default="ci")
    parser.add_argument(
        "--scenario",
        choices=["A", "B", "C", "all"],
        default="all",
        help="Scenario letter, or all",
    )
    parser.add_argument("--json", action="store_true", help="Print structured JSON")
    args = parser.parse_args(argv)
    selected = None if args.scenario == "all" else [args.scenario]
    results = run_suite(scale=args.scale, scenarios=selected)
    if args.json:
        payload = {
            "scale": args.scale,
            "overall_passed": all(r.passed for r in results),
            "results": [r.as_dict() for r in results],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(format_report(results))
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
