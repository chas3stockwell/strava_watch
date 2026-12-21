from benchmarks.race_replay.driver import format_report, percentile, run_scenario_a, run_scenario_b, run_scenario_c, run_suite
from benchmarks.race_replay.scenarios import SCALE_PROFILES


def test_percentile_helper():
    assert percentile([1, 2, 3, 4, 100], 50) == 3
    assert percentile([], 99) == 0.0


def test_scale_profiles_include_full_marathon_counts():
    full = SCALE_PROFILES["full"]
    assert full["runners"] == 50_000
    assert full["spectators"] == 200_000
    assert SCALE_PROFILES["ci"]["runners"] < 100


def test_scenario_a_ci_meets_sla():
    result = run_scenario_a("ci")
    assert result.passed, format_report([result])
    assert result.metrics["p99_read_latency_ms"] < 50
    assert result.metrics["recovery_ratio"] >= 0.95


def test_scenario_b_ci_detects_and_recalibrates():
    result = run_scenario_b("ci")
    assert result.passed, format_report([result])
    assert result.metrics["detect_seconds"] <= 180
    assert result.metrics["pack_error"] > 0.03
    assert result.metrics["pack_scale"] > 1.0


def test_scenario_c_ci_failover():
    result = run_scenario_c("ci")
    assert result.passed, format_report([result])
    assert result.metrics["failover_seconds"] < 5
    assert result.metrics["backup_region"] != result.metrics["killed_region"]


def test_suite_report_contains_overall():
    results = run_suite("ci", scenarios=["C"])
    report = format_report(results)
    assert "OVERALL: PASS" in report
