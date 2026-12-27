"""Offline deterministic time-travel replay engine and run diffing."""

from __future__ import annotations

import copy
import datetime as _dt
import functools
import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .models import (
    SpanKind,
    SpanRecord,
    SpanStatus,
    TokenUsage,
    TraceRun,
    fingerprint_payload,
    load_trace,
    safe_serialize,
)


@dataclass
class StepOverride:
    """Inject a synthetic outcome at a given step during offline time-travel replay."""

    output: Any = None
    error: Exception | None = None
    status: SpanStatus | None = None
    latency_ms: float | None = None
    cost_usd: float | None = None
    model: str | None = None
    note: str = ""


class ReplayMismatchError(RuntimeError):
    """Raised in strict replay mode when an invocation has no matching recorded span."""


class ReplaySession:
    """Drop-in offline recorder/stubber backed by a recorded flight log ($0 API cost).

    Supports the same decorator/method surface as FlightRecorder (@tool, record_llm_call)
    so engineers can execute their real agent logic deterministically offline and inject
    step overrides.
    """

    def __init__(
        self,
        source_trace: TraceRun,
        *,
        overrides: dict[int | str, StepOverride | dict[str, Any]] | None = None,
        output_path: str | Path | None = None,
        strict: bool = False,
        run_id: str | None = None,
    ) -> None:
        self.source_trace = source_trace
        self.strict = strict
        self.run_id = run_id or f"replay_{uuid.uuid4().hex[:10]}"
        self.output_path = Path(output_path) if output_path else None

        self._overrides: dict[int | str, StepOverride] = {}
        for key, raw in (overrides or {}).items():
            if isinstance(raw, StepOverride):
                self._overrides[key] = raw
            elif isinstance(raw, dict):
                self._overrides[key] = StepOverride(
                    output=raw.get("output"),
                    error=raw.get("error"),
                    status=raw.get("status"),
                    latency_ms=raw.get("latency_ms"),
                    cost_usd=raw.get("cost_usd"),
                    model=raw.get("model"),
                    note=str(raw.get("note", "")),
                )
            else:
                self._overrides[key] = StepOverride(output=raw)

        self._consumed_span_ids: set[str] = set()
        self._step_counter: int = 0
        self._cursor_offset_ms: float = 0.0
        self._replayed_spans: list[SpanRecord] = []
        self._override_hits: list[dict[str, Any]] = []
        self._stack: list[str] = []

    @property
    def spans(self) -> list[SpanRecord]:
        return list(self._replayed_spans)

    @property
    def override_hits(self) -> list[dict[str, Any]]:
        return list(self._override_hits)

    def _find_recorded_span(
        self, kind: SpanKind, name: str, input_fp: str
    ) -> SpanRecord | None:
        for sp in self.source_trace.spans:
            if (
                sp.span_id not in self._consumed_span_ids
                and sp.kind == kind
                and sp.name == name
                and sp.input_fingerprint == input_fp
            ):
                self._consumed_span_ids.add(sp.span_id)
                return sp

        if not self.strict:
            for sp in self.source_trace.spans:
                if (
                    sp.span_id not in self._consumed_span_ids
                    and sp.kind == kind
                    and sp.name == name
                ):
                    self._consumed_span_ids.add(sp.span_id)
                    return sp
        return None

    def _lookup_override(self, step_index: int, name: str) -> StepOverride | None:
        if step_index in self._overrides:
            return self._overrides[step_index]
        if name in self._overrides:
            return self._overrides[name]
        return None

    def _append_replayed_span(
        self,
        *,
        step_index: int,
        name: str,
        kind: SpanKind,
        inputs: Any,
        outputs: Any,
        status: SpanStatus,
        duration_ms: float,
        model: str | None = None,
        tokens: TokenUsage | None = None,
        cost_usd: float = 0.0,
        error_type: str | None = None,
        error_message: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> SpanRecord:
        now_utc = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds")
        parent_id = self._stack[-1] if self._stack else None
        depth = len(self._stack)
        rec = SpanRecord(
            span_id=f"rsp_{uuid.uuid4().hex[:10]}",
            run_id=self.run_id,
            step_index=step_index,
            name=name,
            kind=kind,
            start_time_utc=now_utc,
            end_time_utc=now_utc,
            start_offset_ms=self._cursor_offset_ms,
            duration_ms=duration_ms,
            status=status,
            parent_span_id=parent_id,
            depth=depth,
            model=model,
            inputs=safe_serialize(inputs),
            outputs=safe_serialize(outputs),
            input_fingerprint=fingerprint_payload(inputs),
            tokens=tokens or TokenUsage(),
            cost_usd=cost_usd,
            error_type=error_type,
            error_message=error_message,
            metadata=dict(metadata or {}),
        )
        if kind not in ("agent", "chain"):
            self._cursor_offset_ms += duration_ms
        self._replayed_spans.append(rec)
        return rec

    def tool(
        self,
        name: str | None = None,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator that stubs tool execution from the recorded flight log or override."""

        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            span_name = name or func.__name__

            @functools.wraps(func)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                step_index = self._step_counter
                self._step_counter += 1
                inputs = {"args": args, "kwargs": kwargs}
                fp = fingerprint_payload(inputs)
                override = self._lookup_override(step_index, span_name)
                recorded = self._find_recorded_span("tool", span_name, fp)

                meta = dict(metadata or {})
                meta["replayed"] = True
                if override is not None:
                    meta["overridden"] = True
                    if override.note:
                        meta["override_note"] = override.note
                    self._override_hits.append(
                        {"step_index": step_index, "name": span_name, "note": override.note}
                    )
                    dur = override.latency_ms if override.latency_ms is not None else (
                        recorded.duration_ms if recorded else 1.0
                    )
                    if override.error is not None:
                        self._append_replayed_span(
                            step_index=step_index,
                            name=span_name,
                            kind="tool",
                            inputs=inputs,
                            outputs=None,
                            status="error",
                            duration_ms=dur,
                            error_type=type(override.error).__name__,
                            error_message=str(override.error),
                            metadata=meta,
                        )
                        raise override.error
                    self._append_replayed_span(
                        step_index=step_index,
                        name=span_name,
                        kind="tool",
                        inputs=inputs,
                        outputs=override.output,
                        status=override.status or "ok",
                        duration_ms=dur,
                        metadata=meta,
                    )
                    return copy.deepcopy(override.output)

                if recorded is None:
                    if self.strict:
                        raise ReplayMismatchError(
                            f"No recorded tool span matching {span_name!r} at step {step_index}"
                        )
                    result = func(*args, **kwargs)
                    meta["replayed"] = False
                    self._append_replayed_span(
                        step_index=step_index,
                        name=span_name,
                        kind="tool",
                        inputs=inputs,
                        outputs=result,
                        status="ok",
                        duration_ms=0.5,
                        metadata=meta,
                    )
                    return result

                meta["source_span_id"] = recorded.span_id
                if recorded.status == "error":
                    self._append_replayed_span(
                        step_index=step_index,
                        name=span_name,
                        kind="tool",
                        inputs=inputs,
                        outputs=None,
                        status="error",
                        duration_ms=recorded.duration_ms,
                        error_type=recorded.error_type or "RuntimeError",
                        error_message=recorded.error_message or "Replayed recorded error",
                        metadata=meta,
                    )
                    raise RuntimeError(
                        f"[Replayed {recorded.error_type}] {recorded.error_message}"
                    )

                self._append_replayed_span(
                    step_index=step_index,
                    name=span_name,
                    kind="tool",
                    inputs=inputs,
                    outputs=recorded.outputs,
                    status="ok",
                    duration_ms=recorded.duration_ms,
                    metadata=meta,
                )
                return copy.deepcopy(recorded.outputs)

            return wrapper

        return decorator

    def record_llm_call(
        self,
        *,
        model: str,
        prompt: Any,
        response: Any = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: float | None = None,
        name: str | None = None,
        metadata: dict[str, Any] | None = None,
        error: Exception | None = None,
    ) -> SpanRecord:
        """Stub an LLM call from the recorded trace ($0 live API cost) with override support."""
        step_index = self._step_counter
        self._step_counter += 1
        span_name = name or f"llm:{model}"
        inputs_payload = {"model": model, "prompt": prompt}
        fp = fingerprint_payload(inputs_payload)

        override = self._lookup_override(step_index, span_name)
        recorded = self._find_recorded_span("llm", span_name, fp)
        meta = dict(metadata or {})
        meta["replayed"] = True
        meta["live_api_cost_usd"] = 0.0

        if override is not None:
            meta["overridden"] = True
            if override.note:
                meta["override_note"] = override.note
            self._override_hits.append(
                {"step_index": step_index, "name": span_name, "note": override.note}
            )
            dur = (
                override.latency_ms
                if override.latency_ms is not None
                else (recorded.duration_ms if recorded else (latency_ms or 0.0))
            )
            rec = self._append_replayed_span(
                step_index=step_index,
                name=span_name,
                kind="llm",
                inputs=inputs_payload,
                outputs=override.output,
                status="error" if override.error else (override.status or "ok"),
                duration_ms=dur,
                model=override.model or model,
                tokens=recorded.tokens if recorded else TokenUsage(input_tokens, output_tokens, cached_tokens),
                cost_usd=override.cost_usd if override.cost_usd is not None else (
                    recorded.cost_usd if recorded else cost_usd
                ),
                error_type=type(override.error).__name__ if override.error else None,
                error_message=str(override.error) if override.error else None,
                metadata=meta,
            )
            if override.error is not None:
                raise override.error
            return rec

        if recorded is None:
            if self.strict:
                raise ReplayMismatchError(
                    f"No recorded LLM span matching {span_name!r} at step {step_index}"
                )
            return self._append_replayed_span(
                step_index=step_index,
                name=span_name,
                kind="llm",
                inputs=inputs_payload,
                outputs=response,
                status="error" if error else "ok",
                duration_ms=latency_ms or 0.0,
                model=model,
                tokens=TokenUsage(input_tokens, output_tokens, cached_tokens),
                cost_usd=cost_usd,
                error_type=type(error).__name__ if error else None,
                error_message=str(error) if error else None,
                metadata=meta,
            )

        meta["source_span_id"] = recorded.span_id
        return self._append_replayed_span(
            step_index=step_index,
            name=span_name,
            kind="llm",
            inputs=inputs_payload,
            outputs=recorded.outputs,
            status=recorded.status,
            duration_ms=recorded.duration_ms,
            model=recorded.model or model,
            tokens=recorded.tokens,
            cost_usd=recorded.cost_usd,
            error_type=recorded.error_type,
            error_message=recorded.error_message,
            metadata=meta,
        )

    def save(self, path: str | Path | None = None) -> Path:
        """Persist the replayed trace as a standard .jsonl flight log."""
        target = Path(path or self.output_path or f"{self.run_id}.jsonl")
        target.parent.mkdir(parents=True, exist_ok=True)
        now_utc = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds")
        with target.open("w", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "record_type": "run_start",
                        "run_id": self.run_id,
                        "agent_name": self.source_trace.agent_name,
                        "started_at_utc": now_utc,
                        "metadata": {
                            **self.source_trace.metadata,
                            "replayed_from_run_id": self.source_trace.run_id,
                            "override_hits": self._override_hits,
                        },
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            for sp in self._replayed_spans:
                fh.write(json.dumps(sp.to_jsonl_dict(), ensure_ascii=False) + "\n")
            fh.write(
                json.dumps(
                    {
                        "record_type": "run_end",
                        "run_id": self.run_id,
                        "ended_at_utc": now_utc,
                        "span_count": len(self._replayed_spans),
                        "total_cost_usd": round(sum(s.cost_usd for s in self._replayed_spans), 8),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        return target


@dataclass
class ReplayResult:
    run_id: str
    return_value: Any
    spans: list[SpanRecord]
    override_hits: list[dict[str, Any]]
    output_path: Path | None = None


class TimeTravelReplayer:
    """Load any .jsonl flight log and deterministically replay or counterfactual-test it offline."""

    def __init__(self, trace: TraceRun) -> None:
        self.trace = trace

    @classmethod
    def from_file(cls, path: str | Path) -> "TimeTravelReplayer":
        return cls(load_trace(path))

    def replay(
        self,
        agent_fn: Callable[[ReplaySession], Any],
        *,
        overrides: dict[int | str, StepOverride | dict[str, Any]] | None = None,
        output_path: str | Path | None = None,
        strict: bool = False,
    ) -> ReplayResult:
        """Execute agent_fn against a deterministic offline ReplaySession ($0 API cost)."""
        session = ReplaySession(
            self.trace,
            overrides=overrides,
            output_path=output_path,
            strict=strict,
        )
        return_value = agent_fn(session)
        saved_path = session.save(output_path) if output_path else None
        return ReplayResult(
            run_id=session.run_id,
            return_value=return_value,
            spans=session.spans,
            override_hits=session.override_hits,
            output_path=saved_path,
        )

    def replay_trace(
        self,
        *,
        overrides: dict[int | str, StepOverride | dict[str, Any]] | None = None,
        skip_steps: set[int] | None = None,
        output_path: str | Path | None = None,
    ) -> ReplayResult:
        """Replay a recorded trace directly at the log level with step overrides or skipped retries."""
        skip = skip_steps or set()
        session = ReplaySession(self.trace, overrides=overrides, output_path=output_path)
        new_step = 0
        for sp in self.trace.spans:
            if sp.step_index in skip:
                continue
            override = session._lookup_override(sp.step_index, sp.name)
            meta = dict(sp.metadata)
            meta["replayed"] = True
            meta["source_span_id"] = sp.span_id
            if override is not None:
                meta["overridden"] = True
                if override.note:
                    meta["override_note"] = override.note
                session._override_hits.append(
                    {"step_index": sp.step_index, "name": sp.name, "note": override.note}
                )
                session._append_replayed_span(
                    step_index=new_step,
                    name=sp.name,
                    kind=sp.kind,
                    inputs=sp.inputs,
                    outputs=override.output if override.output is not None else sp.outputs,
                    status="error" if override.error else (override.status or "ok"),
                    duration_ms=override.latency_ms if override.latency_ms is not None else sp.duration_ms,
                    model=override.model or sp.model,
                    tokens=sp.tokens,
                    cost_usd=override.cost_usd if override.cost_usd is not None else sp.cost_usd,
                    error_type=type(override.error).__name__ if override.error else None,
                    error_message=str(override.error) if override.error else None,
                    metadata=meta,
                )
            else:
                session._append_replayed_span(
                    step_index=new_step,
                    name=sp.name,
                    kind=sp.kind,
                    inputs=sp.inputs,
                    outputs=sp.outputs,
                    status=sp.status,
                    duration_ms=sp.duration_ms,
                    model=sp.model,
                    tokens=sp.tokens,
                    cost_usd=sp.cost_usd,
                    error_type=sp.error_type,
                    error_message=sp.error_message,
                    metadata=meta,
                )
            new_step += 1

        leaf_end = max(
            (s.start_offset_ms + s.duration_ms for s in session._replayed_spans if s.kind not in ("agent", "chain")),
            default=0.0,
        )
        for s in session._replayed_spans:
            if s.kind in ("agent", "chain") and s.depth == 0 and leaf_end > 0:
                s.duration_ms = round(leaf_end, 3)

        saved_path = session.save(output_path) if output_path else None
        return ReplayResult(
            run_id=session.run_id,
            return_value=None,
            spans=session.spans,
            override_hits=session.override_hits,
            output_path=saved_path,
        )


@dataclass
class StepDivergence:
    step_index: int
    status: str  # "identical" | "changed" | "removed" | "added"
    span_a_name: str | None = None
    span_b_name: str | None = None
    changed_fields: list[str] = field(default_factory=list)
    latency_delta_ms: float = 0.0
    cost_delta_usd: float = 0.0


@dataclass
class RunDiff:
    run_a_id: str
    run_b_id: str
    identical: bool
    first_divergence_step: int | None
    span_count_a: int
    span_count_b: int
    duration_a_ms: float
    duration_b_ms: float
    duration_delta_ms: float
    duration_delta_pct: float
    cost_a_usd: float
    cost_b_usd: float
    cost_delta_usd: float
    tokens_a: int
    tokens_b: int
    tokens_delta: int
    errors_a: int
    errors_b: int
    steps: list[StepDivergence] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_a_id": self.run_a_id,
            "run_b_id": self.run_b_id,
            "identical": self.identical,
            "first_divergence_step": self.first_divergence_step,
            "span_count_a": self.span_count_a,
            "span_count_b": self.span_count_b,
            "duration_a_ms": self.duration_a_ms,
            "duration_b_ms": self.duration_b_ms,
            "duration_delta_ms": self.duration_delta_ms,
            "duration_delta_pct": self.duration_delta_pct,
            "cost_a_usd": self.cost_a_usd,
            "cost_b_usd": self.cost_b_usd,
            "cost_delta_usd": self.cost_delta_usd,
            "tokens_a": self.tokens_a,
            "tokens_b": self.tokens_b,
            "tokens_delta": self.tokens_delta,
            "errors_a": self.errors_a,
            "errors_b": self.errors_b,
            "steps": [
                {
                    "step_index": s.step_index,
                    "status": s.status,
                    "span_a_name": s.span_a_name,
                    "span_b_name": s.span_b_name,
                    "changed_fields": s.changed_fields,
                    "latency_delta_ms": s.latency_delta_ms,
                    "cost_delta_usd": s.cost_delta_usd,
                }
                for s in self.steps
            ],
        }


def diff_runs(run_a: str | Path | TraceRun, run_b: str | Path | TraceRun) -> RunDiff:
    """Compare two flight logs and pinpoint exact step divergence, latency delta, and cost delta."""
    trace_a = run_a if isinstance(run_a, TraceRun) else load_trace(run_a)
    trace_b = run_b if isinstance(run_b, TraceRun) else load_trace(run_b)

    max_len = max(len(trace_a.spans), len(trace_b.spans))
    steps: list[StepDivergence] = []
    first_div: int | None = None

    for idx in range(max_len):
        sp_a = trace_a.spans[idx] if idx < len(trace_a.spans) else None
        sp_b = trace_b.spans[idx] if idx < len(trace_b.spans) else None

        if sp_a is not None and sp_b is None:
            if first_div is None:
                first_div = idx
            steps.append(
                StepDivergence(
                    step_index=idx,
                    status="removed",
                    span_a_name=sp_a.name,
                    span_b_name=None,
                    changed_fields=["span_removed"],
                    latency_delta_ms=round(-sp_a.duration_ms, 3),
                    cost_delta_usd=round(-sp_a.cost_usd, 8),
                )
            )
            continue

        if sp_a is None and sp_b is not None:
            if first_div is None:
                first_div = idx
            steps.append(
                StepDivergence(
                    step_index=idx,
                    status="added",
                    span_a_name=None,
                    span_b_name=sp_b.name,
                    changed_fields=["span_added"],
                    latency_delta_ms=round(sp_b.duration_ms, 3),
                    cost_delta_usd=round(sp_b.cost_usd, 8),
                )
            )
            continue

        assert sp_a is not None and sp_b is not None
        changed: list[str] = []
        if sp_a.name != sp_b.name:
            changed.append("name")
        if sp_a.kind != sp_b.kind:
            changed.append("kind")
        if sp_a.status != sp_b.status:
            changed.append("status")
        if sp_a.model != sp_b.model:
            changed.append("model")
        if sp_a.input_fingerprint != sp_b.input_fingerprint:
            changed.append("inputs")
        if sp_a.outputs != sp_b.outputs:
            changed.append("outputs")
        if sp_a.error_type != sp_b.error_type or sp_a.error_message != sp_b.error_message:
            changed.append("error")

        if changed and first_div is None:
            first_div = idx

        steps.append(
            StepDivergence(
                step_index=idx,
                status="changed" if changed else "identical",
                span_a_name=sp_a.name,
                span_b_name=sp_b.name,
                changed_fields=changed,
                latency_delta_ms=round(sp_b.duration_ms - sp_a.duration_ms, 3),
                cost_delta_usd=round(sp_b.cost_usd - sp_a.cost_usd, 8),
            )
        )

    dur_a = trace_a.total_duration_ms
    dur_b = trace_b.total_duration_ms
    dur_delta = round(dur_b - dur_a, 3)
    dur_pct = round((dur_delta / dur_a) * 100.0, 2) if dur_a > 0 else 0.0

    return RunDiff(
        run_a_id=trace_a.run_id,
        run_b_id=trace_b.run_id,
        identical=(first_div is None),
        first_divergence_step=first_div,
        span_count_a=len(trace_a.spans),
        span_count_b=len(trace_b.spans),
        duration_a_ms=dur_a,
        duration_b_ms=dur_b,
        duration_delta_ms=dur_delta,
        duration_delta_pct=dur_pct,
        cost_a_usd=trace_a.total_cost_usd,
        cost_b_usd=trace_b.total_cost_usd,
        cost_delta_usd=round(trace_b.total_cost_usd - trace_a.total_cost_usd, 8),
        tokens_a=trace_a.total_tokens,
        tokens_b=trace_b.total_tokens,
        tokens_delta=trace_b.total_tokens - trace_a.total_tokens,
        errors_a=trace_a.error_count,
        errors_b=trace_b.error_count,
        steps=steps,
    )
