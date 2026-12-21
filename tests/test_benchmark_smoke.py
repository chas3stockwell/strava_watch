from pathlib import Path

from benchmarks.race_replay.driver import run_suite
from benchmarks.race_replay.report import write_html, write_json


def test_ci_scale_benchmark_and_html_report(tmp_path: Path):
    payload = run_suite(scale="ci")
    assert payload["scenarios"]
    json_path = tmp_path / "benchmark.json"
    html_path = tmp_path / "index.html"
    write_json(json_path, payload)
    write_html(html_path, payload)
    html = html_path.read_text()
    assert "SLA report" in html
    assert json_path.exists()
    failed = [s["name"] for s in payload["scenarios"] if not s["passed"]]
    assert payload["passed"], f"benchmark scenarios failed: {failed} :: {payload}"
