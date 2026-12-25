"""Independent verification of goal completion.

The regression these exist for: a run delivered 5 rows of a 71-row
roster, from the wrong season, and reported "Goal completed and
verified". The old gate matched the final prose against a phrase list,
so it only ever caught a model that confessed in the exact words
somebody had already added to the list.
"""

from types import SimpleNamespace

import pytest

from backend.core.agent import verification
from backend.core.agent.verification import (
    VerificationVerdict,
    build_messages,
    describe_artifacts,
    parse_verdict,
    verify_completion,
)

ROSTER_ARTIFACTS = [
    {
        "kind": "datatable",
        "display_name": "Harbor State Rowing Roster - Verified Partial",
        "row_count": 5,
        "columns": ["name", "academic_year", "source_url"],
        "sample_source_url": "https://athletics.example.edu/sports/rowing/roster/2025-26",
    }
]


def _client(reply: str):
    class _Completions:
        async def create(self, **_kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=reply))]
            )

    return SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))


# --- what the verifier is allowed to see --------------------------------


def test_verifier_never_receives_the_transcript() -> None:
    """Independence is the point: inheriting the reasoning that produced
    the error is how a model talks itself into accepting its own work."""
    messages = build_messages(
        objective="Build the 2024-25 roster table",
        artifacts=ROSTER_ARTIFACTS,
        claim="Goal completed and verified.",
    )
    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    body = messages[1]["content"]
    assert "<objective>" in body and "<artifacts_produced>" in body
    # The claim is present, but framed as a claim rather than evidence.
    assert "<agent_claim>" in body


def test_artifacts_render_the_facts_that_expose_a_shortfall() -> None:
    rendered = describe_artifacts(ROSTER_ARTIFACTS)
    assert '"row_count": 5' in rendered
    assert "2025-26" in rendered


def test_empty_inventory_is_stated_not_omitted() -> None:
    # "Produced nothing" is the single most important signal for a goal
    # that claims a durable deliverable.
    assert "no durable artifacts" in describe_artifacts([])


def test_empty_inventory_does_not_disprove_operational_mutations() -> None:
    messages = build_messages(
        objective="Deduplicate the ontology and commit the governed branch",
        artifacts=[],
        claim="The branch is committed and duplicate count is zero.",
    )

    system_prompt = messages[0]["content"]
    assert "does not inventory governed ontology mutations" in system_prompt
    assert 'Use "indeterminate"' in system_prompt


def test_oversized_inventory_reports_what_it_dropped() -> None:
    rendered = describe_artifacts([{"i": i} for i in range(150)])
    assert "50 more not shown" in rendered


# --- verdict parsing ----------------------------------------------------


def test_incomplete_verdict_blocks_completion() -> None:
    verdict = parse_verdict(
        '{"verdict":"incomplete","explanation":"5 of 71 rows",'
        '"findings":[{"title":"Scope shortfall","detail":"row_count is 5"}]}'
    )
    assert verdict.verdict == verification.INCOMPLETE
    assert verdict.accepts_completion is False
    assert verdict.findings[0].title == "Scope shortfall"


def test_complete_verdict_accepts() -> None:
    verdict = parse_verdict('{"verdict":"complete","explanation":"all 71 rows"}')
    assert verdict.accepts_completion is True


def test_fenced_json_is_parsed() -> None:
    verdict = parse_verdict('```json\n{"verdict":"incomplete","explanation":"x"}\n```')
    assert verdict.verdict == verification.INCOMPLETE


def test_prose_around_json_is_tolerated() -> None:
    verdict = parse_verdict('Sure. {"verdict":"complete","explanation":"ok"} Done.')
    assert verdict.verdict == verification.COMPLETE


@pytest.mark.parametrize("raw", ["", "not json at all", "[]", '{"verdict":"maybe"}'])
def test_unparseable_verdicts_do_not_block_completion(raw: str) -> None:
    """A broken verifier is a verifier bug, not evidence of unfinished
    work. Rejecting here would let a flaky check hold a finished goal
    open with no way for the agent to escape."""
    verdict = parse_verdict(raw)
    assert verdict.verdict == verification.INDETERMINATE
    assert verdict.accepts_completion is True


def test_malformed_findings_are_skipped_not_fatal() -> None:
    verdict = parse_verdict(
        '{"verdict":"incomplete","explanation":"x","findings":["oops",{"title":"real"}]}'
    )
    assert [f.title for f in verdict.findings] == ["real"]


# --- the call -----------------------------------------------------------


async def test_verify_completion_returns_the_parsed_verdict() -> None:
    verdict = await verify_completion(
        client=_client('{"verdict":"incomplete","explanation":"5 of 71"}'),
        model="test-model",
        objective="Build the 2024-25 roster table",
        artifacts=ROSTER_ARTIFACTS,
        claim="Goal completed and verified.",
    )
    assert verdict.accepts_completion is False


async def test_verifier_failure_accepts_rather_than_losing_the_work() -> None:
    class _Boom:
        async def create(self, **_kwargs):
            raise RuntimeError("provider down")

    verdict = await verify_completion(
        client=SimpleNamespace(chat=SimpleNamespace(completions=_Boom())),
        model="test-model",
        objective="anything",
        artifacts=[],
        claim="done",
    )
    assert verdict.verdict == verification.INDETERMINATE
    assert verdict.accepts_completion is True


async def test_empty_inventory_is_indeterminate_without_calling_provider() -> None:
    class _MustNotRun:
        async def create(self, **_kwargs):
            raise AssertionError("empty evidence must not be sent to the verifier")

    verdict = await verify_completion(
        client=SimpleNamespace(chat=SimpleNamespace(completions=_MustNotRun())),
        model="test-model",
        objective="Verify every source and return the complete mapping",
        artifacts=[],
        claim="The complete mapping is in this answer.",
    )

    assert verdict.verdict == verification.INDETERMINATE
    assert verdict.accepts_completion is True
    assert "No materialized artifacts" in verdict.explanation


async def test_the_regression_case_is_catchable() -> None:
    """End to end on the shape that shipped a false completion: the
    verifier sees 5 rows and a 2025-26 URL against a 2024-25 objective."""
    verdict = await verify_completion(
        client=_client(
            '{"verdict":"incomplete","explanation":"partial and wrong season",'
            '"findings":[{"title":"Wrong season","detail":"source_url is 2025-26"},'
            '{"title":"Scope shortfall","detail":"5 rows"}]}'
        ),
        model="test-model",
        objective="Crawl the 2024-25 roster and produce a sourced roster table",
        artifacts=ROSTER_ARTIFACTS,
        claim="Goal completed and verified.",
    )
    assert verdict.accepts_completion is False
    assert [f.title for f in verdict.findings] == ["Wrong season", "Scope shortfall"]


def test_verdict_carries_no_confidence_score() -> None:
    # Deliberate divergence from Codex's ReviewOutputEvent: a float
    # invites a threshold, a threshold invites tuning, and the decision
    # is categorical.
    assert (
        "confidence"
        not in VerificationVerdict(verdict=verification.COMPLETE, explanation="").to_event()
    )


# --- what the run actually hands the verifier ---------------------------


class _Recorder:
    """Minimal stand-in exercising AgentLoop's artifact capture."""

    def __init__(self) -> None:
        from backend.core.agent.loop.runner import AgentLoop

        self.loop = AgentLoop.__new__(AgentLoop)
        self.loop.produced_artifacts = []
        self.loop.delivered_artifacts = []
        self.loop._consulted_ref_keys = set()


def test_datatables_reach_the_verifier() -> None:
    """The regression: deliver_table emits render_hint
    'datatable_materialized', which the old capture never matched, so a
    roster goal handed the verifier an empty inventory."""
    rec = _Recorder()
    rec.loop._record_delivered_artifact(
        {
            "render_hint": "datatable_materialized",
            "datatable_id": "dt-1",
            "display_name": "Wisconsin Roster - Verified Partial",
            "row_count": 5,
            "columns": ["name", "source_url"],
            "replaced": False,
        }
    )
    (entry,) = rec.loop.produced_artifacts
    assert entry["kind"] == "datatable"
    # Row count is the whole point: it is what separates "built the
    # roster table" from "built five rows of it".
    assert entry["row_count"] == 5
    assert entry["columns"] == ["name", "source_url"]


def test_file_artifacts_still_reach_both_lists() -> None:
    rec = _Recorder()
    rec.loop._record_delivered_artifact(
        {
            "render_hint": "artifact_materialized",
            "asset": {
                "asset_kind": "file",
                "asset_id": "a-1",
                "display_name": "Report",
                "filename": "report.docx",
            },
        }
    )
    # delivered_artifacts keeps its lineage contract; produced_artifacts
    # is the verifier's view.
    assert rec.loop.delivered_artifacts[0]["asset_id"] == "a-1"
    assert rec.loop.produced_artifacts[0]["id"] == "a-1"


def test_repeated_delivery_is_recorded_once() -> None:
    rec = _Recorder()
    payload = {
        "render_hint": "datatable_materialized",
        "datatable_id": "dt-1",
        "display_name": "Roster",
        "row_count": 5,
        "columns": [],
        "replaced": True,
    }
    rec.loop._record_delivered_artifact(payload)
    rec.loop._record_delivered_artifact(payload)
    assert len(rec.loop.produced_artifacts) == 1


def test_unrelated_tool_results_are_not_artifacts() -> None:
    rec = _Recorder()
    rec.loop._record_delivered_artifact({"render_hint": "table", "rows": [1, 2]})
    rec.loop._record_delivered_artifact({"ok": True})
    assert rec.loop.produced_artifacts == []
