"""Auto-dispatch of learned resolution per touched entity type after extraction.

The learned engine (resolve_to_fixpoint) is faked so the dispatch guard/skip/
failure-capture logic is tested without the encoder/M3 reranker (unavailable
locally)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.core.ontology.extraction import resolution_dispatch
from backend.core.ontology.extraction.resolution_dispatch import dispatch_document_resolution
from backend.modules.ontology.identity_resolution.fixpoint import FixpointResult, ResolutionPass

pytestmark = pytest.mark.unit


class _FakeSession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.executions: list[tuple[object, dict[str, str]]] = []

    def execute(self, statement: object, params: dict[str, str]) -> None:
        self.executions.append((statement, params))

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


class _FakeFactory:
    """A session_factory whose call returns a context manager yielding one session."""

    def __init__(self) -> None:
        self.session = _FakeSession()

    def __call__(self) -> "_FakeFactory":
        return self

    def __enter__(self) -> _FakeSession:
        return self.session

    def __exit__(self, *args: object) -> bool:
        return False


def _contract() -> SimpleNamespace:
    return SimpleNamespace(contract_id=uuid.uuid4())


def _fixpoint_result(*, auto=2, review=1, cannot_link=1, passes=2) -> FixpointResult:
    result = FixpointResult(converged=True, complete=True)
    for i in range(passes):
        result.passes.append(
            ResolutionPass(
                pass_number=i + 1,
                auto_merges=auto if i == 0 else 0,
                candidate_pairs_truncated=False,
                saturated_entities=0,
                revision_id=uuid.uuid4() if i == 0 else None,
                review=review if i == 0 else 0,
                cannot_link=cannot_link if i == 0 else 0,
                run_id=uuid.uuid4(),
            )
        )
    result.total_auto_merges = auto
    result.total_review = review
    result.total_cannot_link = cannot_link
    return result


def test_dispatch_resolves_types_with_contract_and_skips_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple] = []

    def fake_fixpoint(session, *, tenant_id, project_id, contract_id, entity_type_name):
        calls.append((entity_type_name, contract_id))
        return _fixpoint_result()

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.fixpoint.resolve_to_fixpoint",
        fake_fixpoint,
    )
    project_id = uuid.uuid4()
    person_contract = _contract()
    factory = _FakeFactory()

    summary = dispatch_document_resolution(
        session_factory=factory,
        tenant_id=None,
        project_id=project_id,
        entity_types_touched=["person", "comet"],  # comet has no contract
        resolution_contracts={"person": person_contract},
    )

    # person resolved; comet skipped (no contract).
    assert [c[0] for c in calls] == ["person"]
    assert calls[0][1] == person_contract.contract_id
    assert summary.skipped_no_contract == ["comet"]
    assert len(summary.dispatched) == 1
    assert summary.any_failed is False
    assert factory.session.commits == 1
    assert len(factory.session.executions) == 1
    assert factory.session.executions[0][1] == {
        "lock_key": f"document-resolution:{project_id}:{person_contract.contract_id}"
    }

    person = summary.dispatched[0]
    assert person.entity_type == "person"
    assert person.status == "completed"
    assert person.auto_merge == 2
    assert person.review == 1
    assert person.cannot_link == 1
    assert person.passes == 2
    assert len(person.run_ids) == 2  # one per pass
    assert len(person.revision_ids) == 1  # only the merging pass made a revision


def test_dispatch_with_no_contracts_skips_all_and_stage_is_skipped() -> None:
    summary = dispatch_document_resolution(
        session_factory=_FakeFactory(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        entity_types_touched=["person", "organization"],
        resolution_contracts={},
    )

    assert summary.dispatched == []
    assert summary.skipped_no_contract == ["person", "organization"]
    assert summary.stage_status() == "skipped"
    details = summary.to_stage_details()
    assert details["skipped_no_contract"] == ["person", "organization"]
    assert "reason" in details


def test_dispatch_captures_per_type_failure_without_aborting_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_fixpoint(session, *, tenant_id, project_id, contract_id, entity_type_name):
        if entity_type_name == "person":
            raise RuntimeError("blocking backend exploded")
        return _fixpoint_result(auto=1, review=0, cannot_link=0)

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.fixpoint.resolve_to_fixpoint",
        fake_fixpoint,
    )
    factory = _FakeFactory()

    summary = dispatch_document_resolution(
        session_factory=factory,
        tenant_id=None,
        project_id=uuid.uuid4(),
        entity_types_touched=["person", "organization"],
        resolution_contracts={"person": _contract(), "organization": _contract()},
    )

    # The person failure is captured (loudly) but organization still resolves.
    by_type = {r.entity_type: r for r in summary.dispatched}
    assert by_type["person"].status == "failed"
    assert "exploded" in by_type["person"].error
    assert by_type["organization"].status == "completed"
    assert summary.any_failed is True
    assert summary.stage_status() == "partial"
    assert factory.session.rollbacks == 1  # rolled back the failed type
    assert factory.session.commits == 1  # committed the successful one
    details = summary.to_stage_details()
    assert "person" in details["by_entity_type"]
    assert details["by_entity_type"]["person"]["error"]


def test_dispatch_stage_details_carry_the_three_band_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.fixpoint.resolve_to_fixpoint",
        lambda *a, **k: _fixpoint_result(auto=5, review=3, cannot_link=2, passes=1),
    )

    summary = dispatch_document_resolution(
        session_factory=_FakeFactory(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        entity_types_touched=["person"],
        resolution_contracts={"person": _contract()},
    )

    assert summary.stage_status() == "completed"
    details = summary.to_stage_details()
    band = details["by_entity_type"]["person"]
    assert (band["auto_merge"], band["review"], band["cannot_link"]) == (5, 3, 2)
    assert band["complete"] is True
    assert len(details["resolver_run_ids"]) == 1
    assert resolution_dispatch.dispatch_document_resolution is dispatch_document_resolution
