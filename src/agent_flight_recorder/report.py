"""Self-contained dark-mode interactive HTML waterfall debugger (zero external CDNs)."""

from __future__ import annotations

import html
import json
from pathlib import Path

from .models import TraceRun, load_trace


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>__PAGE_TITLE__</title>
<style>
  :root {
    --bg: #080a0f;
    --surface: #10141d;
    --surface-2: #161c28;
    --border: #232c3d;
    --text: #e6ecf5;
    --muted: #8b98b0;
    --llm: #7c6df7;
    --tool: #10b981;
    --chain: #3b82f6;
    --retrieval: #06b6d4;
    --custom: #f59e0b;
    --error: #ef4444;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    line-height: 1.45;
  }
  header {
    padding: 20px 28px;
    border-bottom: 1px solid var(--border);
    background: linear-gradient(180deg, #0e131e 0%, var(--bg) 100%);
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
  }
  .brand { display: flex; align-items: center; gap: 12px; }
  .badge {
    font-family: var(--mono);
    font-size: 11px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    padding: 4px 8px;
    border-radius: 6px;
    background: rgba(124, 109, 247, 0.16);
    color: #b7adff;
    border: 1px solid rgba(124, 109, 247, 0.35);
  }
  h1 { margin: 0; font-size: 18px; font-weight: 600; letter-spacing: -0.01em; }
  .meta-line { font-family: var(--mono); font-size: 12px; color: var(--muted); }
  .container { max-width: 1440px; margin: 0 auto; padding: 20px 28px 48px; }
  .kpis {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 12px;
    margin-bottom: 20px;
  }
  .kpi {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px 16px;
  }
  .kpi-label {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--muted);
    margin-bottom: 6px;
  }
  .kpi-value { font-family: var(--mono); font-size: 20px; font-weight: 600; }
  .kpi-sub { font-family: var(--mono); font-size: 11px; color: var(--muted); margin-top: 4px; }
  .kpi-value.error { color: var(--error); }
  .controls {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: center;
    margin-bottom: 16px;
  }
  .filter-btn {
    background: var(--surface);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 7px 12px;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
  }
  .filter-btn:hover { border-color: #465572; }
  .filter-btn.active { background: var(--surface-2); border-color: var(--llm); color: #fff; }
  .search-input {
    flex: 1;
    min-width: 220px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    color: var(--text);
    padding: 8px 12px;
    font-size: 13px;
    outline: none;
  }
  .search-input:focus { border-color: var(--llm); }
  .waterfall-wrap {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    overflow: hidden;
  }
  .wf-header {
    display: grid;
    grid-template-columns: 340px 1fr 110px 90px;
    gap: 12px;
    padding: 10px 16px;
    background: var(--surface-2);
    border-bottom: 1px solid var(--border);
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--muted);
  }
  .wf-row { border-bottom: 1px solid rgba(35, 44, 61, 0.7); }
  .wf-row:last-child { border-bottom: none; }
  .wf-main {
    display: grid;
    grid-template-columns: 340px 1fr 110px 90px;
    gap: 12px;
    align-items: center;
    padding: 10px 16px;
    cursor: pointer;
  }
  .wf-main:hover { background: rgba(255, 255, 255, 0.025); }
  .wf-row.has-error .wf-main { background: rgba(239, 68, 68, 0.06); }
  .span-name {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 13px;
    font-weight: 500;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .kind-pill {
    font-family: var(--mono);
    font-size: 10px;
    text-transform: uppercase;
    padding: 2px 6px;
    border-radius: 4px;
    font-weight: 600;
    flex-shrink: 0;
  }
  .kind-llm { background: rgba(124,109,247,0.2); color: #b7adff; }
  .kind-tool { background: rgba(16,185,129,0.2); color: #6ee7b7; }
  .kind-chain, .kind-agent { background: rgba(59,130,246,0.2); color: #93c5fd; }
  .kind-retrieval { background: rgba(6,182,212,0.2); color: #67e8f9; }
  .kind-custom { background: rgba(245,158,11,0.2); color: #fcd34d; }
  .kind-error { background: rgba(239,68,68,0.22); color: #fca5a5; }
  .timeline-track {
    position: relative;
    height: 18px;
    background: rgba(255, 255, 255, 0.03);
    border-radius: 4px;
    overflow: hidden;
  }
  .timeline-bar { position: absolute; top: 3px; height: 12px; min-width: 4px; border-radius: 3px; }
  .bar-llm { background: var(--llm); }
  .bar-tool { background: var(--tool); }
  .bar-chain, .bar-agent { background: var(--chain); }
  .bar-retrieval { background: var(--retrieval); }
  .bar-custom { background: var(--custom); }
  .bar-error { background: var(--error); }
  .num-cell { font-family: var(--mono); font-size: 12px; text-align: right; color: var(--text); }
  .span-detail {
    display: none;
    padding: 14px 18px 18px;
    background: #0c1018;
    border-top: 1px solid var(--border);
  }
  .wf-row.expanded .span-detail { display: block; }
  .detail-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
    gap: 14px;
  }
  .detail-box {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px;
  }
  .detail-box h4 {
    margin: 0 0 8px 0;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--muted);
  }
  pre {
    margin: 0;
    font-family: var(--mono);
    font-size: 12px;
    white-space: pre-wrap;
    word-break: break-word;
    color: #d6e0f0;
    max-height: 320px;
    overflow-y: auto;
  }
  .error-banner {
    margin-bottom: 12px;
    padding: 10px 12px;
    border-radius: 8px;
    background: rgba(239, 68, 68, 0.12);
    border: 1px solid rgba(239, 68, 68, 0.35);
    color: #fecaca;
    font-family: var(--mono);
    font-size: 12px;
  }
  footer { margin-top: 24px; text-align: center; font-size: 12px; color: var(--muted); }
  footer a { color: #b7adff; text-decoration: none; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <span class="badge">Flight Recorder</span>
    <div>
      <h1 id="title">__PAGE_TITLE__</h1>
      <div class="meta-line" id="meta-line"></div>
    </div>
  </div>
  <div class="meta-line">Zero-CDN Offline Waterfall Debugger</div>
</header>

<div class="container">
  <div class="kpis" id="kpis"></div>

  <div class="controls">
    <button class="filter-btn active" data-filter="all">All Spans</button>
    <button class="filter-btn" data-filter="llm">LLM</button>
    <button class="filter-btn" data-filter="tool">Tool</button>
    <button class="filter-btn" data-filter="chain">Chain / Agent</button>
    <button class="filter-btn" data-filter="error">Errors Only</button>
    <input class="search-input" id="search" type="search" placeholder="Filter by span name, model, payload, or error..." />
    <button class="filter-btn" id="toggle-all">Expand All</button>
  </div>

  <div class="waterfall-wrap">
    <div class="wf-header">
      <div>Step &amp; Span</div>
      <div>Execution Waterfall Timeline</div>
      <div style="text-align:right">Duration</div>
      <div style="text-align:right">Cost</div>
    </div>
    <div id="rows"></div>
  </div>

  <footer>
    Generated by <strong>agent-flight-recorder</strong> &middot; Built by <a href="https://datamatix.pro" target="_blank" rel="noopener">Datamatix.pro</a>
  </footer>
</div>

<script id="trace-data" type="application/json">__EMBEDDED_JSON__</script>
<script>
(function() {
  var data = JSON.parse(document.getElementById("trace-data").textContent);
  var summary = data.summary;
  var spans = data.spans || [];
  var totalDur = Math.max(summary.total_duration_ms || 0, 1);

  document.getElementById("meta-line").textContent =
    "run_id=" + summary.run_id + "  |  agent=" + summary.agent_name + "  |  started=" + (summary.started_at_utc || "n/a");

  var slowestSub = summary.slowest_span
    ? "Slowest: " + summary.slowest_span.name + " (" + summary.slowest_span.duration_ms.toFixed(1) + " ms)"
    : "No spans";

  var kpis = [
    { label: "Total Duration", value: summary.total_duration_ms.toFixed(1) + " ms", sub: slowestSub, isError: false },
    { label: "Total Spend", value: "$" + summary.total_cost_usd.toFixed(5), sub: "Recorded inference cost", isError: false },
    { label: "Total Tokens", value: summary.total_tokens.toLocaleString(), sub: "In: " + summary.total_input_tokens.toLocaleString() + " / Out: " + summary.total_output_tokens.toLocaleString(), isError: false },
    { label: "Spans", value: String(summary.span_count), sub: (summary.span_count - summary.error_count) + " ok / " + summary.error_count + " error", isError: summary.error_count > 0 }
  ];
  document.getElementById("kpis").innerHTML = kpis.map(function(k) {
    return '<div class="kpi"><div class="kpi-label">' + k.label + '</div>'
      + '<div class="kpi-value ' + (k.isError ? "error" : "") + '">' + k.value + '</div>'
      + '<div class="kpi-sub">' + k.sub + '</div></div>';
  }).join("");

  var currentFilter = "all";
  var searchQuery = "";
  var allExpanded = false;

  function esc(str) {
    return String(str).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function render() {
    var container = document.getElementById("rows");
    var filtered = spans.filter(function(sp) {
      if (currentFilter === "error" && sp.status !== "error") return false;
      if (currentFilter === "chain" && !(sp.kind === "chain" || sp.kind === "agent")) return false;
      if ((currentFilter === "llm" || currentFilter === "tool") && sp.kind !== currentFilter) return false;
      if (searchQuery) {
        if (JSON.stringify(sp).toLowerCase().indexOf(searchQuery) === -1) return false;
      }
      return true;
    });

    if (!filtered.length) {
      container.innerHTML = '<div style="padding:24px;color:var(--muted);text-align:center">No spans match current filters.</div>';
      return;
    }

    container.innerHTML = filtered.map(function(sp) {
      var leftPct = Math.min(99, Math.max(0, (sp.start_offset_ms / totalDur) * 100));
      var widthPct = Math.min(100 - leftPct, Math.max(0.8, (sp.duration_ms / totalDur) * 100));
      var isErr = sp.status === "error";
      var barClass = isErr ? "bar-error" : "bar-" + sp.kind;
      var pillClass = isErr ? "kind-error" : "kind-" + sp.kind;
      var indentPx = Math.min(5, sp.depth || 0) * 14;
      var errBlock = isErr
        ? '<div class="error-banner"><strong>' + esc(sp.error_type || "Error") + ':</strong> '
          + esc(sp.error_message || "")
          + (sp.error_traceback ? "\n\n" + esc(sp.error_traceback) : "") + '</div>'
        : "";
      var tokSummary = sp.tokens ? (sp.tokens.input_tokens + " in / " + sp.tokens.output_tokens + " out") : "0";
      var fpShort = (sp.input_fingerprint || "").slice(0, 16);

      return '<div class="wf-row ' + (isErr ? "has-error" : "") + ' ' + (allExpanded ? "expanded" : "") + '">'
        + '<div class="wf-main" onclick="this.parentElement.classList.toggle(\'expanded\')">'
        + '<div class="span-name" style="padding-left:' + indentPx + 'px" title="' + esc(sp.name) + '">'
        + '<span style="color:var(--muted);font-family:var(--mono);font-size:11px">#' + sp.step_index + '</span>'
        + '<span class="kind-pill ' + pillClass + '">' + esc(isErr ? "ERR" : sp.kind) + '</span>'
        + '<span>' + esc(sp.name) + '</span></div>'
        + '<div class="timeline-track" title="offset=' + sp.start_offset_ms.toFixed(1) + 'ms, duration=' + sp.duration_ms.toFixed(1) + 'ms">'
        + '<div class="timeline-bar ' + barClass + '" style="left:' + leftPct.toFixed(2) + '%;width:' + widthPct.toFixed(2) + '%"></div></div>'
        + '<div class="num-cell">' + sp.duration_ms.toFixed(1) + ' ms</div>'
        + '<div class="num-cell">' + (sp.cost_usd > 0 ? "$" + sp.cost_usd.toFixed(5) : "-") + '</div></div>'
        + '<div class="span-detail">' + errBlock
        + '<div class="meta-line" style="margin-bottom:10px">'
        + 'span_id=' + esc(sp.span_id) + ' | parent=' + esc(sp.parent_span_id || "root")
        + ' | model=' + esc(sp.model || "n/a") + ' | tokens=' + tokSummary + ' | sha256=' + esc(fpShort)
        + '</div>'
        + '<div class="detail-grid">'
        + '<div class="detail-box"><h4>Inputs</h4><pre>' + esc(JSON.stringify(sp.inputs, null, 2)) + '</pre></div>'
        + '<div class="detail-box"><h4>Outputs</h4><pre>' + esc(JSON.stringify(sp.outputs, null, 2)) + '</pre></div>'
        + '</div></div></div>';
    }).join("");
  }

  document.querySelectorAll(".filter-btn[data-filter]").forEach(function(btn) {
    btn.addEventListener("click", function() {
      document.querySelectorAll(".filter-btn[data-filter]").forEach(function(b) { b.classList.remove("active"); });
      btn.classList.add("active");
      currentFilter = btn.dataset.filter;
      render();
    });
  });

  document.getElementById("search").addEventListener("input", function(e) {
    searchQuery = e.target.value.trim().toLowerCase();
    render();
  });

  document.getElementById("toggle-all").addEventListener("click", function(e) {
    allExpanded = !allExpanded;
    e.target.textContent = allExpanded ? "Collapse All" : "Expand All";
    render();
  });

  render();
})();
</script>
</body>
</html>
"""


def _safe_json_for_script(obj: object) -> str:
    """Serialize JSON safely for embedding inside an HTML <script> tag."""
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def render_html(trace: TraceRun, *, title: str | None = None) -> str:
    """Render a standalone, offline interactive HTML waterfall debugger for a TraceRun."""
    page_title = title or f"Agent Flight Recorder — {trace.agent_name} ({trace.run_id})"
    escaped_title = html.escape(page_title)
    payload = {
        "summary": trace.summary_dict(),
        "spans": [sp.to_jsonl_dict() for sp in trace.spans],
    }
    embedded_json = _safe_json_for_script(payload)
    return (
        _HTML_TEMPLATE.replace("__PAGE_TITLE__", escaped_title).replace(
            "__EMBEDDED_JSON__", embedded_json
        )
    )


def export_html(
    trace_path: str | Path | TraceRun,
    output_path: str | Path,
    *,
    title: str | None = None,
) -> Path:
    """Generate a standalone interactive HTML waterfall report from a .jsonl trace."""
    trace = trace_path if isinstance(trace_path, TraceRun) else load_trace(trace_path)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(trace, title=title), encoding="utf-8")
    return out
