"""Crash-safe append-only black-box trace recorder for multi-step AI agents."""

from __future__ import annotations

import contextvars
import datetime as _dt
import functools
import json
import os
import threading
import time
import traceback
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

from .models import (
    SpanKind,
    SpanRecord,
    SpanStatus,
    TokenUsage,
    fingerprint_payload,
    safe_serialize,
)

F = TypeVar("F", bound=Callable[..., Any])

_ACTIVE_SPAN_STACK: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "afr_active_span_stack", default=()
)


def _utc_now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds")


class ActiveSpan:
    """Mutable handle yielded inside FlightRecorder.start_span()."""

    def __init__(self, span_id: str, name: str, kind: SpanKind) -> None:
        self.span_id = span_id
        self.name = name
        self.kind = kind
        self.inputs: Any = None
        self.outputs: Any = None
        self.model: str | None = None
        self.tokens: TokenUsage = TokenUsage()
        self.cost_usd: float = 0.0
        self.metadata: dict[str, Any] = {}
        self.status: SpanStatus = "ok"
        self.error_type: str | None = None
        self.error_message: str | None = None
        self.error_traceback: str | None = None

    def set_inputs(self, inputs: Any) -> None:
        self.inputs = inputs

    def set_outputs(self, outputs: Any) -> None:
        self.outputs = outputs

    def set_llm_metrics(
        self,
        *,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        self.model = model
        self.tokens = TokenUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
        )
        self.cost_usd = cost_usd

    def set_metadata(self, **kwargs: Any) -> None:
        self.metadata.update(kwargs)


class FlightRecorder:
    """Append-only black-box trace recorder for AI agent executions.

    Usage:
        with FlightRecorder("trace.jsonl", agent_name="support-agent") as rec:
            @rec.tool()
            def lookup_order(order_id: str) -> dict:
                return {"order_id": order_id, "status": "shipped"}

            rec.record_llm_call(
                model="grok-3",
                prompt="Summarize order status",
                response="Order is shipped.",
                input_tokens=120,
                output_tokens=24,
                cost_usd=0.00072,
            )
    """

    def __init__(
        self,
        trace_path: str | Path,
        *,
        run_id: str | None = None,
        agent_name: str = "agent",
        metadata: dict[str, Any] | None = None,
        fsync: bool = False,
        overwrite: bool = True,
    ) -> None:
        self.trace_path = Path(trace_path)
        self.run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
        self.agent_name = agent_name
        self.metadata: dict[str, Any] = dict(metadata or {})
        self.fsync = fsync
        self.overwrite = overwrite

        self._lock = threading.RLock()
        self._file: Any = None
        self._started_perf: float = 0.0
        self._started_utc: str = ""
        self._step_counter: int = 0
        self._spans: list[SpanRecord] = []
        self._closed: bool = False

    @property
    def spans(self) -> list[SpanRecord]:
        with self._lock:
            return list(self._spans)

    def start(self) -> "FlightRecorder":
        with self._lock:
            if self._file is not None:
                return self
            self.trace_path.parent.mkdir(parents=True, exist_ok=True)
            mode = "w" if self.overwrite else "a"
            self._file = self.trace_path.open(mode, encoding="utf-8")
            self._started_perf = time.perf_counter()
            self._started_utc = _utc_now_iso()
            self._closed = False
            self._write_record(
                {
                    "record_type": "run_start",
                    "run_id": self.run_id,
                    "agent_name": self.agent_name,
                    "started_at_utc": self._started_utc,
                    "metadata": safe_serialize(self.metadata),
                }
            )
            return self

    def close(self) -> None:
        with self._lock:
            if self._closed or self._file is None:
                return
            self._write_record(
                {
                    "record_type": "run_end",
                    "run_id": self.run_id,
                    "ended_at_utc": _utc_now_iso(),
                    "span_count": len(self._spans),
                    "total_cost_usd": round(sum(s.cost_usd for s in self._spans), 8),
                }
            )
            self._file.close()
            self._file = None
            self._closed = True

    def __enter__(self) -> "FlightRecorder":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _ensure_started(self) -> None:
        if self._file is None:
            self.start()

    def _write_record(self, payload: dict[str, Any]) -> None:
        assert self._file is not None
        line = json.dumps(safe_serialize(payload), ensure_ascii=False)
        self._file.write(line + "\n")
        self._file.flush()
        if self.fsync:
            os.fsync(self._file.fileno())

    def _next_step_index(self) -> int:
        with self._lock:
            idx = self._step_counter
            self._step_counter += 1
            return idx

    @contextmanager
    def start_span(
        self,
        name: str,
        *,
        kind: SpanKind = "chain",
        inputs: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[ActiveSpan]:
        """Context manager that records a hierarchical span with crash-safe flush."""
        self._ensure_started()
        stack = _ACTIVE_SPAN_STACK.get()
        parent_id = stack[-1] if stack else None
        depth = len(stack)
        span_id = f"sp_{uuid.uuid4().hex[:10]}"
        step_index = self._next_step_index()

        active = ActiveSpan(span_id=span_id, name=name, kind=kind)
        active.inputs = inputs
        if metadata:
            active.metadata.update(metadata)

        start_perf = time.perf_counter()
        start_offset_ms = (start_perf - self._started_perf) * 1000.0
        start_utc = _utc_now_iso()

        token = _ACTIVE_SPAN_STACK.set((*stack, span_id))
        try:
            yield active
        except BaseException as exc:
            active.status = "error"
            active.error_type = type(exc).__name__
            active.error_message = str(exc)
            active.error_traceback = traceback.format_exc()
            raise
        finally:
            _ACTIVE_SPAN_STACK.reset(token)
            duration_ms = (time.perf_counter() - start_perf) * 1000.0
            end_utc = _utc_now_iso()
            record = SpanRecord(
                span_id=span_id,
                run_id=self.run_id,
                step_index=step_index,
                name=name,
                kind=kind,
                start_time_utc=start_utc,
                end_time_utc=end_utc,
                start_offset_ms=start_offset_ms,
                duration_ms=duration_ms,
                status=active.status,
                parent_span_id=parent_id,
                depth=depth,
                model=active.model,
                inputs=safe_serialize(active.inputs),
                outputs=safe_serialize(active.outputs),
                input_fingerprint=fingerprint_payload(active.inputs),
                tokens=active.tokens,
                cost_usd=active.cost_usd,
                error_type=active.error_type,
                error_message=active.error_message,
                error_traceback=active.error_traceback,
                metadata=safe_serialize(active.metadata),
            )
            with self._lock:
                self._spans.append(record)
                self._write_record(record.to_jsonl_dict())

    def span(
        self,
        name: str | None = None,
        *,
        kind: SpanKind = "chain",
        metadata: dict[str, Any] | None = None,
    ) -> Callable[[F], F]:
        """Decorator that records any Python function call as a span."""

        def decorator(func: F) -> F:
            span_name = name or func.__name__

            @functools.wraps(func)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                inputs = {"args": args, "kwargs": kwargs}
                with self.start_span(span_name, kind=kind, inputs=inputs, metadata=metadata) as sp:
                    result = func(*args, **kwargs)
                    sp.set_outputs(result)
                    return result

            return wrapper  # type: ignore[return-value]

        return decorator

    def tool(
        self,
        name: str | None = None,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> Callable[[F], F]:
        """Decorator specifically for agent tool calls."""
        return self.span(name=name, kind="tool", metadata=metadata)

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
        """Record a completed LLM inference call directly into the flight log."""
        self._ensure_started()
        stack = _ACTIVE_SPAN_STACK.get()
        parent_id = stack[-1] if stack else None
        depth = len(stack)
        span_id = f"sp_{uuid.uuid4().hex[:10]}"
        step_index = self._next_step_index()

        now_perf = time.perf_counter()
        duration = float(latency_ms) if latency_ms is not None else 0.0
        start_offset_ms = max(0.0, (now_perf - self._started_perf) * 1000.0 - duration)
        end_utc = _utc_now_iso()
        start_utc = (
            _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(milliseconds=duration)
        ).isoformat(timespec="milliseconds")

        inputs_payload = {"model": model, "prompt": prompt}
        status: SpanStatus = "error" if error is not None else "ok"
        record = SpanRecord(
            span_id=span_id,
            run_id=self.run_id,
            step_index=step_index,
            name=name or f"llm:{model}",
            kind="llm",
            start_time_utc=start_utc,
            end_time_utc=end_utc,
            start_offset_ms=start_offset_ms,
            duration_ms=duration,
            status=status,
            parent_span_id=parent_id,
            depth=depth,
            model=model,
            inputs=safe_serialize(inputs_payload),
            outputs=safe_serialize(response),
            input_fingerprint=fingerprint_payload(inputs_payload),
            tokens=TokenUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_tokens=cached_tokens,
            ),
            cost_usd=cost_usd,
            error_type=type(error).__name__ if error else None,
            error_message=str(error) if error else None,
            error_traceback=None,
            metadata=safe_serialize(metadata or {}),
        )
        with self._lock:
            self._spans.append(record)
            self._write_record(record.to_jsonl_dict())
        return record
