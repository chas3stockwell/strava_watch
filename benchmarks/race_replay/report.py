"""Structured JSON and static HTML SLA / benchmark reports."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable


def write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str) + "\n")


def _status_badge(passed: bool) -> str:
    color = "#0f7b3a" if passed else "#b42318"
    label = "PASS" if passed else "FAIL"
    return (
        f'<span style="background:{color};color:#fff;padding:2px 8px;'
        f'border-radius:999px;font-size:12px;font-weight:700">{label}</span>'
    )


def render_html(payload: Dict[str, Any]) -> str:
    scenarios: Iterable[Dict[str, Any]] = payload.get("scenarios", [])
    rows = []
    for scenario in scenarios:
        checks = "".join(
            "<li>{} — {}</li>".format(
                check["name"],
                "pass" if check["passed"] else "fail: " + str(check.get("detail", "")),
            )
            for check in scenario.get("checks", [])
        )
        metrics = "".join(
            f"<tr><td>{key}</td><td>{value}</td></tr>"
            for key, value in scenario.get("metrics", {}).items()
        )
        rows.append(
            f"""
            <section class="card">
              <h2>{scenario["name"]} {_status_badge(scenario["passed"])}</h2>
              <p>{scenario.get("description", "")}</p>
              <table>{metrics}</table>
              <ul>{checks}</ul>
            </section>
            """
        )
    overall = payload.get("passed", False)
    generated = payload.get("generated_at", datetime.now(timezone.utc).isoformat())
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>strava_watch race replay SLA report</title>
  <style>
    body {{ font-family: ui-sans-serif, system-ui, sans-serif; margin: 0; background: #f6f7f9; color: #1b1f24; }}
    header {{ background: #111827; color: white; padding: 28px 32px; }}
    main {{ max-width: 960px; margin: 24px auto; padding: 0 16px 48px; }}
    .card {{ background: white; border-radius: 12px; padding: 20px 24px; margin: 16px 0; box-shadow: 0 1px 2px rgba(0,0,0,.06); }}
    table {{ width: 100%; border-collapse: collapse; margin: 12px 0; }}
    td {{ border-bottom: 1px solid #eee; padding: 6px 0; }}
    td:last-child {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .muted {{ color: #6b7280; }}
  </style>
</head>
<body>
  <header>
    <h1>strava_watch race replay SLA report</h1>
    <p>Scale: {payload.get("scale")} · Overall {_status_badge(overall)}</p>
    <p class="muted">Generated {generated}</p>
  </header>
  <main>
    <section class="card">
      <h2>Run parameters</h2>
      <table>
        {''.join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in payload.get("parameters", {}).items())}
      </table>
    </section>
    {''.join(rows)}
    <section class="card">
      <h2>API docs</h2>
      <p>OpenAPI schema: <a href="openapi.json">openapi.json</a> ·
         <a href="api.html">interactive API docs</a></p>
    </section>
  </main>
</body>
</html>
"""


def write_html(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html(payload))


API_DOCS_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <title>strava_watch API docs</title>
  <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css"/>
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
  <script>
    window.ui = SwaggerUIBundle({ url: "openapi.json", dom_id: "#swagger-ui" });
  </script>
</body>
</html>
"""
