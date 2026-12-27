"""Core data models, canonical fingerprinting, and JSONL trace loading."""

from __future__ import annotations

import dataclasses
import datetime as _dt
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

SpanKind = Literal["agent", "llm", "tool", "chain", "retrieval", "custom"]
SpanStatus = Literal["ok", "error"]


def safe_serialize(value: Any) -> Any:
    """Recursively convert arbitrary Python objects into JSON-serializable primitives."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, (_dt.datetime, _dt.date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return safe_serialize(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(k): safe_serialize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [safe_serialize(item) for item in value]
    return repr(value)


def fingerprint_payload(payload: Any) -> str:
    """Compute a deterministic SHA-256 hex digest for any JSON-serializable payload."""
    canonical = json.dumps(
        safe_serialize(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def to_dict(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
            "total_tokens": self.total_tokens,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TokenUsage":
        if not data:
            return cls()
        return cls(
            input_tokens=int(data.get("input_tokens", 0)),
            output_tokens=int(data.get("output_tokens", 0)),
            cached_tokens=int(data.get("cached_tokens", 0)),
        )


@dataclass
class SpanRecord:
    span_id: str
    run_id: str
    step_index: int
    name: str
    kind: SpanKind
    start_time_utc: str
    end_time_utc: str
    start_offset_ms: float
    duration_ms: float
    status: SpanStatus = "ok"
    parent_span_id: str | None = None
    depth: int = 0
    model: str | None = None
    inputs: Any = None
    outputs: Any = None
    input_fingerprint: str = ""
    tokens: TokenUsage = field(default_factory=TokenUsage)
    cost_usd: float = 0.0
    error_type: str | None = None
    error_message: str | None = None
    error_traceback: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_jsonl_dict(self) -> dict[str, Any]:
        return {
            "record_type": "span",
            "span_id": self.span_id,
            "run_id": self.run_id,
            "step_index": self.step_index,
            "name": self.name,
            "kind": self.kind,
            "start_time_utc": self.start_time_utc,
            "end_time_utc": self.end_time_utc,
            "start_offset_ms": round(self.start_offset_ms, 3),
            "duration_ms": round(self.duration_ms, 3),
            "status": self.status,
            "parent_span_id": self.parent_span_id,
            "depth": self.depth,
            "model": self.model,
            "inputs": safe_serialize(self.inputs),
            "outputs": safe_serialize(self.outputs),
            "input_fingerprint": self.input_fingerprint,
            "tokens": self.tokens.to_dict(),
            "cost_usd": round(self.cost_usd, 8),
            "error_type": self.error_type,
            "error_message": self.error_message,
            "error_traceback": self.error_traceback,
            "metadata": safe_serialize(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SpanRecord":
        return cls(
            span_id=str(data["span_id"]),
            run_id=str(data.get("run_id", "")),
            step_index=int(data.get("step_index", 0)),
            name=str(data["name"]),
            kind=data.get("kind", "custom"),
            start_time_utc=str(data.get("start_time_utc", "")),
            end_time_utc=str(data.get("end_time_utc", "")),
            start_offset_ms=float(data.get("start_offset_ms", 0.0)),
            duration_ms=float(data.get("duration_ms", 0.0)),
            status=data.get("status", "ok"),
            parent_span_id=data.get("parent_span_id"),
            depth=int(data.get("depth", 0)),
            model=data.get("model"),
            inputs=data.get("inputs"),
            outputs=data.get("outputs"),
            input_fingerprint=str(data.get("input_fingerprint", "")),
            tokens=TokenUsage.from_dict(data.get("tokens")),
            cost_usd=float(data.get("cost_usd", 0.0)),
            error_type=data.get("error_type"),
            error_message=data.get("error_message"),
            error_traceback=data.get("error_traceback"),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class TraceRun:
    run_id: str
    agent_name: str
    started_at_utc: str
    ended_at_utc: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    spans: list[SpanRecord] = field(default_factory=list)
    source_path: str | None = None

    @property
    def total_duration_ms(self) -> float:
        if not self.spans:
            return 0.0
        end_ms = max(s.start_offset_ms + s.duration_ms for s in self.spans)
        return round(end_ms, 3)

    @property
    def total_cost_usd(self) -> float:
        return round(sum(s.cost_usd for s in self.spans), 8)

    @property
    def total_input_tokens(self) -> int:
        return sum(s.tokens.input_tokens for s in self.spans)

    @property
    def total_output_tokens(self) -> int:
        return sum(s.tokens.output_tokens for s in self.spans)

    @property
    def total_cached_tokens(self) -> int:
        return sum(s.tokens.cached_tokens for s in self.spans)

    @property
    def total_tokens(self) -> int:
        return self.total_input_tokens + self.total_output_tokens

    @property
    def error_count(self) -> int:
        return sum(1 for s in self.spans if s.status == "error")

    @property
    def slowest_span(self) -> SpanRecord | None:
        if not self.spans:
            return None
        # Prefer leaf/execution spans (llm/tool/retrieval) when present
        exec_spans = [s for s in self.spans if s.kind in ("llm", "tool", "retrieval")]
        candidates = exec_spans if exec_spans else self.spans
        return max(candidates, key=lambda s: s.duration_ms)

    def summary_dict(self) -> dict[str, Any]:
        slowest = self.slowest_span
        return {
            "run_id": self.run_id,
            "agent_name": self.agent_name,
            "started_at_utc": self.started_at_utc,
            "ended_at_utc": self.ended_at_utc,
            "span_count": len(self.spans),
            "error_count": self.error_count,
            "total_duration_ms": self.total_duration_ms,
            "total_input_tokens": self.total_input_tokens,
            "total_output_tokens": self.total_output_tokens,
            "total_cached_tokens": self.total_cached_tokens,
            "total_tokens": self.total_tokens,
            "total_cost_usd": self.total_cost_usd,
            "slowest_span": {
                "step_index": slowest.step_index,
                "name": slowest.name,
                "kind": slowest.kind,
                "duration_ms": slowest.duration_ms,
            }
            if slowest
            else None,
            "metadata": self.metadata,
        }


def load_trace(path: str | Path) -> TraceRun:
    """Load a crash-safe .jsonl flight log into a structured TraceRun.

    Tolerates a truncated trailing line (e.g., if the agent process crashed mid-write).
    """
    trace_path = Path(path)
    if not trace_path.exists():
        raise FileNotFoundError(f"Flight trace not found: {trace_path}")

    run_id = trace_path.stem
    agent_name = "unknown-agent"
    started_at = ""
    ended_at: str | None = None
    metadata: dict[str, Any] = {}
    spans: list[SpanRecord] = []

    raw_lines = trace_path.read_text(encoding="utf-8").splitlines()
    for idx, line in enumerate(raw_lines):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            # Crash-safe tolerance: ignore a corrupted final line only.
            if idx == len(raw_lines) - 1:
                break
            raise ValueError(f"Corrupted JSONL record at line {idx + 1} in {trace_path}")

        rtype = obj.get("record_type", "span")
        if rtype == "run_start":
            run_id = str(obj.get("run_id", run_id))
            agent_name = str(obj.get("agent_name", agent_name))
            started_at = str(obj.get("started_at_utc", started_at))
            metadata = dict(obj.get("metadata") or {})
        elif rtype == "run_end":
            ended_at = str(obj.get("ended_at_utc", "")) or ended_at
            if obj.get("metadata"):
                metadata.update(obj["metadata"])
        elif rtype == "span":
            spans.append(SpanRecord.from_dict(obj))

    spans.sort(key=lambda s: s.step_index)
    return TraceRun(
        run_id=run_id,
        agent_name=agent_name,
        started_at_utc=started_at,
        ended_at_utc=ended_at,
        metadata=metadata,
        spans=spans,
        source_path=str(trace_path),
    )
