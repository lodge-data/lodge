"""Synthetic probes for critical user journeys.

A *probe* is a bounded check that exercises one critical path
(DB connectivity, object storage health, realtime reachability)
and reports ``ok`` / ``failed`` with a duration. The probe
runner ticks every 5 minutes by default, persists each result,
and dispatches an alert via the existing alerting service when
a probe fails.

Probes are deliberately bounded:

- Each has a per-probe timeout (default 10s) so a hung
  dependency cannot wedge the runner.
- Each runs a single read; no writes, no side effects beyond
  the result row.
- The probe function returns ``ProbeResult(ok, error_text)`` —
  exception handling lives in the runner so probe authors
  don't have to remember to catch.

Probes can be registered from anywhere via the same
``register_probe`` import. The starter set covers the
operationally-load-bearing paths: DB up, object storage up,
realtime service reachable.
"""

from backend.modules.synthetic_probes.registry import (
    ProbeFunc,
    ProbeResult,
    all_probes,
    get_probe,
    register_probe,
)
from backend.modules.synthetic_probes.runner import run_all_probes

__all__ = [
    "ProbeFunc",
    "ProbeResult",
    "all_probes",
    "get_probe",
    "register_probe",
    "run_all_probes",
]
