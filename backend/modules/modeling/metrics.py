"""Bounded operational metrics for governed model serving."""

from __future__ import annotations

from prometheus_client import Counter, Histogram

MODEL_DEPLOYMENT_TRANSITIONS = Counter(
    "lodge_model_deployment_transitions_total",
    "Model deployment lifecycle transitions.",
    ("state",),
)
MODEL_INFERENCE_REQUESTS = Counter(
    "lodge_model_inference_requests_total",
    "Governed live inference requests by terminal outcome and cold-start state.",
    ("outcome", "cold_start"),
)
MODEL_INFERENCE_LATENCY = Histogram(
    "lodge_model_inference_latency_seconds",
    "End-to-end live inference latency.",
    ("outcome",),
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300),
)
MODEL_INFERENCE_ACCRUED_COST = Counter(
    "lodge_model_inference_accrued_cost_microusd_total",
    "Rate-card accrued live inference cost in micro-USD.",
    ("outcome",),
)


def observe_inference(
    *,
    outcome: str,
    latency_ms: int,
    accrued_cost_microusd: int,
    cold_start: bool | None,
) -> None:
    cold_label = "unknown" if cold_start is None else str(cold_start).lower()
    MODEL_INFERENCE_REQUESTS.labels(outcome=outcome, cold_start=cold_label).inc()
    MODEL_INFERENCE_LATENCY.labels(outcome=outcome).observe(latency_ms / 1000)
    MODEL_INFERENCE_ACCRUED_COST.labels(outcome=outcome).inc(accrued_cost_microusd)


__all__ = ["MODEL_DEPLOYMENT_TRANSITIONS", "observe_inference"]
