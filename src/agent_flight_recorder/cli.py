"""Command-line interface for agent-flight-recorder."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .models import load_trace
from .replay import diff_runs
from .report import export_html


def _cmd_inspect(args: argparse.Namespace) -> int:
    trace = load_trace(args.trace)
    if args.json:
        print(json.dumps(trace.summary_dict(), indent=2))
        return 0

    slowest = trace.slowest_span
    print("=" * 78)
    print("AGENT FLIGHT RECORDER — TRACE INSPECTION")
    print("=" * 78)
    print(f"Run ID          : {trace.run_id}")
    print(f"Agent           : {trace.agent_name}")
    print(f"Spans           : {len(trace.spans)} total ({len(trace.spans) - trace.error_count} ok, {trace.error_count} error)")
    print(f"Total Duration  : {trace.total_duration_ms:.2f} ms")
    print(f"Total Tokens    : {trace.total_tokens:,} ({trace.total_input_tokens:,} in / {trace.total_output_tokens:,} out)")
    print(f"Total Cost      : $" + f"{trace.total_cost_usd:.6f}")
    if slowest:
        print(f"Slowest Step    : #{slowest.step_index} {slowest.name} [{slowest.kind}] ({slowest.duration_ms:.2f} ms)")
    print("-" * 78)
    print(f"{'#':<4} {'Kind':<10} {'Status':<7} {'Duration':>10} {'Tokens':>9} {'Cost':>11}  Span")
    print("-" * 78)
    for sp in trace.spans:
        indent = "  " * min(sp.depth, 4)
        status_lbl = "ERR" if sp.status == "error" else "OK"
        cost_str = ("$" + f"{sp.cost_usd:.5f}") if sp.cost_usd > 0 else "-"
        tok_str = f"{sp.tokens.total_tokens:,}" if sp.tokens.total_tokens > 0 else "-"
        print(
            f"{sp.step_index:<4} {sp.kind:<10} {status_lbl:<7} "
            f"{sp.duration_ms:>8.1f}ms {tok_str:>9} {cost_str:>11}  {indent}{sp.name}"
        )
    print("=" * 78)
    return 0


def _cmd_html(args: argparse.Namespace) -> int:
    out = export_html(args.trace, args.output, title=args.title)
    size_kb = out.stat().st_size / 1024.0
    print(f"Generated interactive HTML waterfall: {out} ({size_kb:.1f} KB)")
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    result = diff_runs(args.run_a, args.run_b)
    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
        return 0

    print("=" * 78)
    print("AGENT FLIGHT RECORDER — RUN DIFF")
    print("=" * 78)
    print(f"Run A           : {result.run_a_id} ({result.span_count_a} spans, {result.errors_a} errors)")
    print(f"Run B           : {result.run_b_id} ({result.span_count_b} spans, {result.errors_b} errors)")
    print(f"Identical       : {'YES' if result.identical else 'NO'}")
    print(
        f"First Divergence: "
        f"{'None (runs are identical)' if result.first_divergence_step is None else f'Step #{result.first_divergence_step}'}"
    )
    print(
        f"Duration Delta  : {result.duration_a_ms:.1f}ms -> {result.duration_b_ms:.1f}ms "
        f"({result.duration_delta_ms:+.1f}ms / {result.duration_delta_pct:+.1f}%)"
    )
    print(
        f"Cost Delta      : $" + f"{result.cost_a_usd:.6f} -> $" + f"{result.cost_b_usd:.6f} "
        f"({result.cost_delta_usd:+.6f})"
    )
    print(f"Tokens Delta    : {result.tokens_a:,} -> {result.tokens_b:,} ({result.tokens_delta:+,})")
    print("-" * 78)
    print(f"{'#':<4} {'Status':<10} {'Run A Span':<24} {'Run B Span':<24} {'Delta ms':>10}  Changes")
    print("-" * 78)
    for st in result.steps:
        a_name = (st.span_a_name or "-")[:23]
        b_name = (st.span_b_name or "-")[:23]
        changes = ", ".join(st.changed_fields) if st.changed_fields else "-"
        print(
            f"{st.step_index:<4} {st.status.upper():<10} {a_name:<24} {b_name:<24} "
            f"{st.latency_delta_ms:>+9.1f}  {changes}"
        )
    print("=" * 78)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flight-recorder",
        description="Black-box trace recorder, offline time-travel replay & HTML waterfall debugger for AI agents.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="Inspect a .jsonl flight trace in the terminal.")
    p_inspect.add_argument("trace", type=Path, help="Path to the .jsonl trace file.")
    p_inspect.add_argument("--json", action="store_true", help="Output summary as JSON.")
    p_inspect.set_defaults(func=_cmd_inspect)

    p_html = sub.add_parser("html", help="Export a self-contained dark-mode HTML waterfall debugger.")
    p_html.add_argument("trace", type=Path, help="Path to the .jsonl trace file.")
    p_html.add_argument("-o", "--output", type=Path, required=True, help="Output .html file path.")
    p_html.add_argument("--title", type=str, default=None, help="Optional HTML report title.")
    p_html.set_defaults(func=_cmd_html)

    p_diff = sub.add_parser("diff", help="Diff two .jsonl flight traces step by step.")
    p_diff.add_argument("run_a", type=Path, help="Baseline .jsonl trace file.")
    p_diff.add_argument("run_b", type=Path, help="Candidate / replayed .jsonl trace file.")
    p_diff.add_argument("--json", action="store_true", help="Output diff as JSON.")
    p_diff.set_defaults(func=_cmd_diff)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
