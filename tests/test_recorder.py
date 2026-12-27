"""Tests for FlightRecorder span nesting, fingerprinting, and crash-safe JSONL."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_flight_recorder import FlightRecorder, fingerprint_payload, load_trace


def test_nested_spans_and_llm_recording(tmp_path: Path) -> None:
    trace_file = tmp_path / "nested.jsonl"

    with FlightRecorder(trace_file, run_id="run_test_1", agent_name="researcher") as rec:
        @rec.tool("fetch_doc")
        def fetch_doc(doc_id: str) -> dict:
            return {"doc_id": doc_id, "text": "Agentic systems need black-box traces."}

        with rec.start_span("root_pipeline", kind="agent", inputs={"query": "tracing"}) as root:
            doc = fetch_doc("DOC-1")
            llm = rec.record_llm_call(
                model="grok-3",
                prompt=f"Summarize: {doc['text']}",
                response="Black-box traces enable deterministic replay.",
                input_tokens=150,
                output_tokens=25,
                cached_tokens=50,
                cost_usd=0.000825,
                latency_ms=120.5,
            )
            root.set_outputs({"summary": llm.outputs})

    trace = load_trace(trace_file)
    assert trace.run_id == "run_test_1"
    assert trace.agent_name == "researcher"
    assert len(trace.spans) == 3
    assert trace.error_count == 0
    assert trace.total_input_tokens == 150
    assert trace.total_output_tokens == 25
    assert trace.total_cached_tokens == 50
    assert trace.total_tokens == 175
    assert trace.total_cost_usd == pytest.approx(0.000825)

    # Verify parent-child hierarchy
    root_span = next(s for s in trace.spans if s.name == "root_pipeline")
    tool_span = next(s for s in trace.spans if s.name == "fetch_doc")
    llm_span = next(s for s in trace.spans if s.kind == "llm")

    assert root_span.parent_span_id is None
    assert root_span.depth == 0
    assert tool_span.parent_span_id == root_span.span_id
    assert tool_span.depth == 1
    assert llm_span.parent_span_id == root_span.span_id
    assert llm_span.depth == 1
    assert len(tool_span.input_fingerprint) == 64


def test_exception_capture_and_crash_safe_truncated_tail(tmp_path: Path) -> None:
    trace_file = tmp_path / "crash.jsonl"

    with FlightRecorder(trace_file, run_id="run_err", fsync=True) as rec:
        @rec.tool("unstable_api")
        def unstable_api(x: int) -> int:
            raise ValueError(f"bad payload: {x}")

        with pytest.raises(ValueError, match="bad payload: 42"):
            unstable_api(42)

    # Simulate an abrupt mid-write crash by appending a partial JSON line
    with trace_file.open("a", encoding="utf-8") as fh:
        fh.write('{"record_type": "span", "span_id": "corrupt_half_line')

    trace = load_trace(trace_file)
    assert len(trace.spans) == 1
    assert trace.error_count == 1
    err_span = trace.spans[0]
    assert err_span.status == "error"
    assert err_span.error_type == "ValueError"
    assert "bad payload: 42" in (err_span.error_message or "")
    assert err_span.error_traceback is not None


def test_fingerprint_determinism() -> None:
    fp1 = fingerprint_payload({"b": 2, "a": [1, 2, 3]})
    fp2 = fingerprint_payload({"a": [1, 2, 3], "b": 2})
    fp3 = fingerprint_payload({"a": [1, 2, 4], "b": 2})
    assert fp1 == fp2
    assert fp1 != fp3
