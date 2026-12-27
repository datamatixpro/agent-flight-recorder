"""Tests for HTML waterfall generator and flight-recorder CLI commands."""

from __future__ import annotations

import json
from pathlib import Path

from agent_flight_recorder import FlightRecorder, StepOverride, TimeTravelReplayer, export_html
from agent_flight_recorder.cli import main as cli_main


def _make_sample_traces(tmp_path: Path) -> tuple[Path, Path]:
    run_a = tmp_path / "run_a.jsonl"
    run_b = tmp_path / "run_b.jsonl"
    with FlightRecorder(run_a, run_id="cli_run_a", agent_name="cli-agent") as rec:
        @rec.tool("sql_query")
        def sql_query(q: str) -> list[dict]:
            return [{"rows": 3}]

        sql_query("SELECT * FROM accounts")
        rec.record_llm_call(
            name="planner",
            model="grok-3",
            prompt="Analyze accounts",
            response="3 enterprise accounts found.",
            input_tokens=200,
            output_tokens=30,
            cost_usd=0.001,
            latency_ms=180.0,
        )

    TimeTravelReplayer.from_file(run_a).replay_trace(
        overrides={
            1: StepOverride(
                output="3 enterprise accounts found (fast path).",
                latency_ms=90.0,
                cost_usd=0.0004,
            )
        },
        output_path=run_b,
    )
    return run_a, run_b


def test_html_report_is_self_contained(tmp_path: Path) -> None:
    run_a, _ = _make_sample_traces(tmp_path)
    out_html = tmp_path / "waterfall.html"
    export_html(run_a, out_html, title="Unit Test Waterfall")

    content = out_html.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in content
    assert "Unit Test Waterfall" in content
    assert "cli_run_a" in content
    assert "sql_query" in content
    # Must contain zero external CDN script/stylesheet links
    assert "https://cdn." not in content
    assert "unpkg.com" not in content
    assert "cdnjs.cloudflare.com" not in content


def test_cli_inspect_html_and_diff(tmp_path: Path, capsys) -> None:
    run_a, run_b = _make_sample_traces(tmp_path)
    out_html = tmp_path / "cli_report.html"

    assert cli_main(["inspect", str(run_a)]) == 0
    inspect_out = capsys.readouterr().out
    assert "cli_run_a" in inspect_out
    assert "sql_query" in inspect_out

    assert cli_main(["inspect", str(run_a), "--json"]) == 0
    parsed_summary = json.loads(capsys.readouterr().out)
    assert parsed_summary["span_count"] == 2
    assert parsed_summary["total_tokens"] == 230

    assert cli_main(["html", str(run_a), "-o", str(out_html)]) == 0
    assert out_html.exists()
    capsys.readouterr()

    assert cli_main(["diff", str(run_a), str(run_b)]) == 0
    diff_out = capsys.readouterr().out
    assert "Step #1" in diff_out

    assert cli_main(["diff", str(run_a), str(run_b), "--json"]) == 0
    parsed_diff = json.loads(capsys.readouterr().out)
    assert parsed_diff["identical"] is False
    assert parsed_diff["first_divergence_step"] == 1
