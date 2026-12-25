"""Payload size and latency of the per-row method and the transitions read.

Opt-in: set ``LODGE_TRANSITIONS_BENCH_OUT`` to a directory, and optionally
``LODGE_TRANSITIONS_PLAYERS`` and ``LODGE_TRANSITIONS_BENCH_SEASONS``. Writes
``report.json`` and each method's raw requests and responses, which the
app-level equivalence harness replays.
"""

from __future__ import annotations

import gzip
import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.config import settings
from backend.models.projects.projects import Project
from backend.tests.integration.misc import transitions_support as support
from backend.tests.integration.misc.transitions_fixtures import (  # noqa: F401
    PLAYERS,
    SummaryWorker,
    roster_fixture,
    summary_builds_fixture,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

GENDER = "MALE"


@pytest.mark.skipif(
    not os.environ.get("LODGE_TRANSITIONS_BENCH_OUT"),
    reason="payload and latency measurement; set LODGE_TRANSITIONS_BENCH_OUT to run",
)
def test_measure_payload_and_latency_old_and_new(
    admin_client: TestClient,
    project: Project,
    roster: support.Dataset,
    summary_builds: SummaryWorker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both methods on the same data, every shape built; writes numbers and raw responses.

    ``stored`` is a repeat answered by the read cache. ``computed`` turns the read
    cache off, so each read renders from its built projection under current policy.
    Both are in-process (no network), so they compare server work, not transfer time.
    """

    out = Path(os.environ["LODGE_TRANSITIONS_BENCH_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    # Two seasons by default; three also exercises role changes against the season before.
    seasons = support.SEASONS[-int(os.environ.get("LODGE_TRANSITIONS_BENCH_SEASONS", "2")) :]

    def run(bodies: list[dict[str, Any]]) -> dict[str, Any]:
        size, packed, elapsed, payloads = 0, 0, 0.0, []
        for body in bodies:
            started = time.perf_counter()
            response = support.post(admin_client, project, body, {"Accept-Encoding": "identity"})
            elapsed += time.perf_counter() - started
            assert response.status_code == 200, response.text
            size += len(response.content)
            packed += len(gzip.compress(response.content, 6))
            payloads.append(response.json())
        return {
            "bytes": size,
            "gzip_bytes": packed,
            "seconds": round(elapsed, 4),
            "requests": len(bodies),
            "payloads": payloads,
        }

    methods = {
        "old": [
            support.row_read_body(GENDER, season, position, wire="columnar")
            for season in seasons
            for position in support.POSITIONS
        ],
        "new": [
            support.transitions_body(GENDER, seasons),
            support.transitions_body(
                GENDER,
                seasons,
                rows="none",
                count_by=[{"field": "sp_team_id"}, {"field": "sp_position"}],
            ),
        ],
        "new_prior_shares": [
            support.transitions_body(GENDER, seasons[-2:], rows="all", count_by=[], order_by="end")
        ],
    }
    for bodies in methods.values():
        run(bodies)
    summary_builds.build()
    report: dict[str, Any] = {"players": PLAYERS, "stints": len(roster.stints)}
    for label, bodies in methods.items():
        run(bodies)
        stored = run(bodies)
        with monkeypatch.context() as patch:
            patch.setattr(settings, "read_cache_enabled", False)
            computed = run(bodies)
        exchanges = {"requests": bodies, "responses": computed.pop("payloads")}
        (out / f"{label}.json").write_text(json.dumps(exchanges))
        stored.pop("payloads")
        report[label] = {"stored": stored, "computed": computed}
    (out / "report.json").write_text(json.dumps(report, indent=2))
