"""Tests for offline TimeTravelReplayer, step overrides, and diff_runs."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_flight_recorder import (
    FlightRecorder,
    ReplayMismatchError,
    StepOverride,
    TimeTravelReplayer,
    diff_runs,
    load_trace,
)


def _record_baseline(trace_path: Path) -> None:
    with FlightRecorder(trace_path, run_id="baseline_run", agent_name="order-bot") as rec:
        @rec.tool("lookup_inventory")
        def lookup_inventory(sku: str) -> dict:
            return {"sku": sku, "in_stock": False, "qty": 0}

        inv = lookup_inventory("DMX-08")
        rec.record_llm_call(
            name="decision_llm",
            model="grok-3",
            prompt={"sku": "DMX-08", "in_stock": inv["in_stock"]},
            response={"decision": "backorder"},
            input_tokens=300,
            output_tokens=40,
            cost_usd=0.0015,
            latency_ms=250.0,
        )


def test_offline_replay_with_zero_live_calls_and_override(tmp_path: Path) -> None:
    base_file = tmp_path / "base.jsonl"
    replay_file = tmp_path / "replay.jsonl"
    _record_baseline(base_file)

    live_calls = {"count": 0}

    def agent_fn(session) -> dict:
        @session.tool("lookup_inventory")
        def lookup_inventory(sku: str) -> dict:
            live_calls["count"] += 1
            raise AssertionError("Live tool must NOT be called during offline replay!")

        inv = lookup_inventory("DMX-08")
        llm = session.record_llm_call(
            name="decision_llm",
            model="grok-3",
            prompt={"sku": "DMX-08", "in_stock": inv["in_stock"]},
            response={"decision": "should_be_overridden"},
        )
        return {"inv": inv, "decision": llm.outputs}

    replayer = TimeTravelReplayer.from_file(base_file)
    res = replayer.replay(
        agent_fn,
        overrides={
            0: StepOverride(
                output={"sku": "DMX-08", "in_stock": True, "qty": 42},
                latency_ms=5.0,
                note="Injected in-stock warehouse state",
            ),
            "decision_llm": StepOverride(
                output={"decision": "ship_now"},
                latency_ms=110.0,
                cost_usd=0.0008,
                note="Faster routed model response",
            ),
        },
        output_path=replay_file,
    )

    assert live_calls["count"] == 0
    assert res.return_value["inv"]["in_stock"] is True
    assert res.return_value["decision"]["decision"] == "ship_now"
    assert len(res.override_hits) == 2
    assert replay_file.exists()

    diff = diff_runs(base_file, replay_file)
    assert not diff.identical
    assert diff.first_divergence_step == 0
    assert "outputs" in diff.steps[0].changed_fields
    assert diff.cost_delta_usd == pytest.approx(-0.0007)
    assert diff.duration_delta_ms < 0


def test_strict_replay_mismatch_raises(tmp_path: Path) -> None:
    base_file = tmp_path / "base.jsonl"
    _record_baseline(base_file)
    replayer = TimeTravelReplayer.from_file(base_file)

    def divergent_agent(session) -> None:
        @session.tool("unrecorded_tool")
        def unrecorded_tool() -> str:
            return "nope"

        unrecorded_tool()

    with pytest.raises(ReplayMismatchError):
        replayer.replay(divergent_agent, strict=True)


def test_diff_identical_runs(tmp_path: Path) -> None:
    base_file = tmp_path / "base.jsonl"
    _record_baseline(base_file)
    diff = diff_runs(base_file, base_file)
    assert diff.identical is True
    assert diff.first_divergence_step is None
    assert diff.cost_delta_usd == 0.0
    assert diff.duration_delta_ms == 0.0
