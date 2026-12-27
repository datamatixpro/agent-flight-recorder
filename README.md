# agent-flight-recorder

**Zero-infrastructure black-box trace recorder, offline deterministic time-travel replay engine, and self-contained interactive HTML waterfall debugger for multi-step AI agents.**

- **Zero runtime dependencies** — pure Python 3.10+ stdlib. Instant `pip install`, zero telemetry servers, zero vendor lock-in.
- **Crash-safe append-only `.jsonl` flight logs** — every LLM call, tool invocation, nested span, token count, USD cost, exception traceback, and SHA-256 input fingerprint is flushed line-by-line (optional `fsync=True`).
- **Offline deterministic time-travel replay ($0 API cost)** — stub recorded LLM & tool responses from any flight log, inject counterfactual step overrides (*"what if tool X returned Y instead?"*), and diff runs to pinpoint exact divergence steps, latency deltas, and cost deltas.
- **Standalone dark-mode HTML waterfall debugger** — zero external CDNs, works air-gapped in any browser with search, kind/error filters, and expandable JSON payloads.

---

## Architecture

```mermaid
flowchart LR
    A["Multi-Step AI Agent<br/>(@tool, @span, record_llm_call)"] -->|Append-Only Flush + SHA-256| B["Flight Log (.jsonl)<br/>Crash-Safe Black Box"]
    B --> C["TimeTravelReplayer<br/>Offline Stubs + Step Overrides ($0)"]
    C --> D["Counterfactual Trace (.jsonl)"]
    B --> E["diff_runs(A, B)<br/>Exact Divergence + Latency/Cost Delta"]
    D --> E
    B --> F["export_html()<br/>Zero-CDN Interactive Waterfall"]
```

---

## 60-Second Quickstart

```bash
pip install -e .
```

### 1. Record an Agent Flight Log

```python
from agent_flight_recorder import FlightRecorder

with FlightRecorder("run_001.jsonl", agent_name="support-agent") as rec:
    @rec.tool("billing_lookup")
    def billing_lookup(account_id: str) -> dict:
        return {"account_id": account_id, "eligible_credit_usd": 625.0}

    with rec.start_span("ticket_workflow", kind="agent", inputs={"ticket": "TKT-884"}) as root:
        billing = billing_lookup("ACCT-7741")
        llm = rec.record_llm_call(
            name="resolution_planner",
            model="grok-3",
            prompt={"billing": billing},
            response={"action": "issue_credit", "amount_usd": 625.0},
            input_tokens=1680,
            output_tokens=210,
            cost_usd=0.00819,
            latency_ms=60.0,
        )
        root.set_outputs(llm.outputs)
```

### 2. Offline Time-Travel Replay & Run Diff ($0 API Cost)

```python
from agent_flight_recorder import StepOverride, TimeTravelReplayer, diff_runs

replayer = TimeTravelReplayer.from_file("run_001.jsonl")
replayer.replay_trace(
    overrides={
        3: StepOverride(
            output={"account_id": "ACCT-7741", "eligible_credit_usd": 625.0},
            status="ok",
            latency_ms=18.0,
            note="Simulate healthy billing API on attempt 1",
        )
    },
    skip_steps={4},
    output_path="run_001_replayed.jsonl",
)

diff = diff_runs("run_001.jsonl", "run_001_replayed.jsonl")
print(diff.first_divergence_step, diff.duration_delta_ms, diff.cost_delta_usd)
```

### 3. CLI Inspection, Diffing & Offline HTML Waterfall

```bash
python examples/demo_agent_workflow.py
flight-recorder inspect examples/artifacts/demo_run_original.jsonl
flight-recorder diff examples/artifacts/demo_run_original.jsonl examples/artifacts/demo_run_replayed.jsonl
flight-recorder html examples/artifacts/demo_run_original.jsonl -o waterfall.html
```

#### Real CLI Output

```text
==============================================================================
AGENT FLIGHT RECORDER — TRACE INSPECTION
==============================================================================
Run ID          : run_prod_001
Agent           : enterprise-support-agent
Spans           : 7 total (6 ok, 1 error)
Total Duration  : 202.66 ms
Total Tokens    : 2,374 (2,100 in / 274 out)
Total Cost      : $0.008348
Slowest Step    : #5 resolution_planner [llm] (60.00 ms)
------------------------------------------------------------------------------
#    Kind       Status    Duration    Tokens        Cost  Span
------------------------------------------------------------------------------
0    agent      OK         202.5ms         -           -  support_ticket_workflow
1    llm        OK          35.0ms       484    $0.00016    triage_classifier
2    tool       OK          20.1ms         -           -    kb_search
3    tool       ERR         45.9ms         -           -    billing_ledger_lookup
4    tool       OK          25.1ms         -           -    billing_ledger_lookup
5    llm        OK          60.0ms     1,890    $0.00819    resolution_planner
6    tool       OK          15.1ms         -           -    issue_sla_credit
==============================================================================
```

```text
==============================================================================
AGENT FLIGHT RECORDER — RUN DIFF
==============================================================================
Run A           : run_prod_001 (7 spans, 1 errors)
Run B           : replay_50a3ad0e97 (6 spans, 0 errors)
Identical       : NO
First Divergence: Step #3
Duration Delta  : 202.7ms -> 148.2ms (-54.5ms / -26.9%)
Cost Delta      : $0.008348 -> $0.008348 (+0.000000)
Tokens Delta    : 2,374 -> 2,374 (+0)
==============================================================================
```

---

## Development & Testing

```bash
pip install -e ".[dev]"
pytest -v
```

## License

Apache-2.0 — see [LICENSE](LICENSE).

---

Built with precision by **[Datamatix.pro](https://datamatix.pro)** — Forward-Deployed AI Engineering & Production Agentic Systems.  
Looking for turnkey production agent kits (**DMX-08**, **DMX-16**, **DMX-17**) or dedicated **Forward-Deployed AI Sprints**? Visit [https://datamatix.pro](https://datamatix.pro).

---

## Enterprise, Pro Packs & Forward-Deployed Engineering

**Start free. Deploy with an engineering partner.** The single-node `agent-flight-recorder` engine is open source under the [Apache License 2.0](LICENSE), and you can use, modify, and self-host it under those terms.

When your team needs to record, replay, and investigate agent behavior across your team, **[Datamatix.pro](https://datamatix.pro/)** offers commercial Pro Packs, ready-to-deploy governed agent kits, and **14-day Forward-Deployed Engineering sprints** that take a scoped workflow from discovery to production.

- **Production Observability & SLA:** [Discuss a Pro Pack or enterprise deployment](mailto:info@datamatix.pro?subject=agent-flight-recorder%20-%20Enterprise%20inquiry).
- **Related DMX Pack:** [Agentic Evals & Benchmark Harness](https://datamatix.pro/product/agentic-evals-benchmark-harness/).
- **Explore the stack:** [All nine Datamatix.pro open-core engines](https://github.com/datamatixpro/datamatixpro).
- **Talk to engineering:** [info@datamatix.pro](mailto:info@datamatix.pro) · [datamatix.pro](https://datamatix.pro/)
