"""CLI: python -m benchmarks.race_replay --scale ci|local|full"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from strava_watch.api import app

from .driver import run_suite
from .report import API_DOCS_HTML, write_html, write_json


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the race replay benchmark suite")
    parser.add_argument("--scale", choices=["ci", "local", "full"], default="ci")
    parser.add_argument("--runners", type=int, default=None, help="Override executed runner count")
    parser.add_argument("--json", type=Path, default=Path("reports/benchmark.json"))
    parser.add_argument("--html", type=Path, default=Path("reports/index.html"))
    parser.add_argument("--openapi", type=Path, default=Path("reports/openapi.json"))
    args = parser.parse_args(argv)

    payload = run_suite(scale=args.scale, runners=args.runners)
    write_json(args.json, payload)
    write_html(args.html, payload)
    args.openapi.parent.mkdir(parents=True, exist_ok=True)
    args.openapi.write_text(json.dumps(app.openapi(), indent=2) + "\n")
    api_docs = args.html.parent / "api.html"
    api_docs.write_text(API_DOCS_HTML)
    print(json.dumps({"passed": payload["passed"], "json": str(args.json), "html": str(args.html)}))
    return 0 if payload["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
