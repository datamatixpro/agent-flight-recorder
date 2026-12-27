"""End-to-end demo: Enterprise support agent with flaky billing API retry,
offline time-travel replay with step override, run diffing, and HTML waterfall export.
"""

from __future__ import annotations

import time
from pathlib import Path

from agent_flight_recorder import (
    FlightRecorder,
    StepOverride,
    TimeTravelReplayer,
    diff_runs,
    export_html,
)

ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"


def run_enterprise_support_agent(
    recorder: FlightRecorder,
    ticket_id: str,
    customer_tier: str = "enterprise",
) -> dict:
    """Simulated multi-step enterprise support/research agent."""
    attempts = {"billing": 0}

    @recorder.tool("kb_search")
    def kb_search(query: str) -> dict:
        time.sleep(0.020)
        return {
            "query": query,
            "articles": [
                {"id": "KB-401", "title": "Enterprise SLA Credit Policy", "score": 0.94},
                {"id": "KB-419", "title": "Automated Invoice Reconciliation", "score": 0.88},
            ],
        }

    @recorder.tool("billing_ledger_lookup")
    def billing_ledger_lookup(account_id: str) -> dict:
        attempts["billing"] += 1
        if attempts["billing"] == 1:
            time.sleep(0.045)
            raise TimeoutError("Upstream billing ledger timed out after 2500ms")
        time.sleep(0.025)
        return {
            "account_id": account_id,
            "plan": "Enterprise Annual",
            "mrr_usd": 12500,
            "eligible_credit_usd": 625.0,
        }

    @recorder.tool("issue_sla_credit")
    def issue_sla_credit(account_id: str, amount_usd: float) -> dict:
        time.sleep(0.015)
        return {
            "credit_id": "CRD-99812",
            "account_id": account_id,
            "amount_usd": amount_usd,
            "status": "approved",
        }

    with recorder.start_span(
        "support_ticket_workflow",
        kind="agent",
        inputs={"ticket_id": ticket_id, "customer_tier": customer_tier},
    ) as root:
        time.sleep(0.035)
        triage = recorder.record_llm_call(
            name="triage_classifier",
            model="grok-3-mini",
            prompt=f"Classify ticket {ticket_id}: Customer reports 45-min API outage on Enterprise plan.",
            response={"intent": "sla_credit_request", "priority": "P1", "account_id": "ACCT-7741"},
            input_tokens=420,
            output_tokens=64,
            cost_usd=0.000158,
            latency_ms=35.0,
        )
        account_id = triage.outputs["account_id"]

        kb_results = kb_search("enterprise SLA outage credit policy")

        # Flaky billing tool with automatic retry
        billing_info = None
        for _ in range(2):
            try:
                billing_info = billing_ledger_lookup(account_id)
                break
            except TimeoutError:
                continue

        assert billing_info is not None

        time.sleep(0.060)
        synthesis = recorder.record_llm_call(
            name="resolution_planner",
            model="grok-3",
            prompt={
                "kb_hits": len(kb_results["articles"]),
                "billing": billing_info,
                "instruction": "Draft resolution and approve eligible SLA credit.",
            },
            response={
                "action": "issue_sla_credit",
                "amount_usd": billing_info["eligible_credit_usd"],
                "customer_reply": (
                    "We confirmed the 45-minute incident on your Enterprise plan and issued "
                    "an automatic $625.00 SLA credit (CRD-99812)."
                ),
            },
            input_tokens=1680,
            output_tokens=210,
            cost_usd=0.00819,
            latency_ms=60.0,
        )

        credit = issue_sla_credit(account_id, synthesis.outputs["amount_usd"])
        final_result = {
            "ticket_id": ticket_id,
            "credit": credit,
            "reply": synthesis.outputs["customer_reply"],
        }
        root.set_outputs(final_result)
        return final_result


def main() -> None:
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    original_trace = ARTIFACTS_DIR / "demo_run_original.jsonl"
    replayed_trace = ARTIFACTS_DIR / "demo_run_replayed.jsonl"
    html_report = ARTIFACTS_DIR / "demo_waterfall.html"

    # 1. Record a real multi-step agent run (with a flaky billing timeout & retry)
    with FlightRecorder(
        original_trace,
        run_id="run_prod_001",
        agent_name="enterprise-support-agent",
        metadata={"environment": "production", "ticket_id": "TKT-2026-884"},
    ) as rec:
        result = run_enterprise_support_agent(rec, ticket_id="TKT-2026-884")

    print(f"[1/4] Recorded original run -> {original_trace}")
    print(f"      Final credit issued: {result['credit']['credit_id']} ($" + f"{result['credit']['amount_usd']})")

    # 2. Offline time-travel replay ($0 API cost): what if billing_ledger_lookup succeeded on attempt 1?
    replayer = TimeTravelReplayer.from_file(original_trace)
    replay_res = replayer.replay_trace(
        overrides={
            3: StepOverride(
                output={
                    "account_id": "ACCT-7741",
                    "plan": "Enterprise Annual",
                    "mrr_usd": 12500,
                    "eligible_credit_usd": 625.0,
                },
                status="ok",
                latency_ms=18.0,
                note="Simulated healthy billing API on attempt 1 (eliminates timeout retry)",
            )
        },
        skip_steps={4},  # Skip the redundant retry span
        output_path=replayed_trace,
    )
    print(f"[2/4] Offline time-travel replay -> {replay_res.output_path} (overrides={len(replay_res.override_hits)})")

    # 3. Diff original vs counterfactual replay
    diff = diff_runs(original_trace, replayed_trace)
    print(
        f"[3/4] Run diff: first_divergence=step #{diff.first_divergence_step}, "
        f"errors {diff.errors_a}->{diff.errors_b}, "
        f"duration_delta={diff.duration_delta_ms:+.1f}ms ({diff.duration_delta_pct:+.1f}%)"
    )

    # 4. Export standalone dark-mode HTML waterfall debugger
    export_html(original_trace, html_report, title="Enterprise Support Agent — Production Flight Log")
    print(f"[4/4] Interactive HTML waterfall -> {html_report}")


if __name__ == "__main__":
    main()
