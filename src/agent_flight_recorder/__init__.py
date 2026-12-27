"""agent-flight-recorder: Black-box trace recorder, offline time-travel replay, and HTML waterfall debugger."""

from .models import SpanKind, SpanRecord, SpanStatus, TokenUsage, TraceRun, fingerprint_payload, load_trace
from .recorder import ActiveSpan, FlightRecorder
from .replay import (
    ReplayMismatchError,
    ReplayResult,
    ReplaySession,
    RunDiff,
    StepDivergence,
    StepOverride,
    TimeTravelReplayer,
    diff_runs,
)
from .report import export_html, render_html

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "ActiveSpan",
    "FlightRecorder",
    "ReplayMismatchError",
    "ReplayResult",
    "ReplaySession",
    "RunDiff",
    "SpanKind",
    "SpanRecord",
    "SpanStatus",
    "StepDivergence",
    "StepOverride",
    "TimeTravelReplayer",
    "TokenUsage",
    "TraceRun",
    "diff_runs",
    "export_html",
    "fingerprint_payload",
    "load_trace",
    "render_html",
]
