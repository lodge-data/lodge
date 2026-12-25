"""Unit tests for the schema refiner service.

The LLM is never called: ``_get_agent`` / ``_complete`` are the two seams
the tests monkeypatch to inject a canned structured response, mirroring the
tabular LLM-proposer tests. Everything else runs against the shared
rolled-back session with the ``project`` fixture.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest
from sqlmodel import Session

import backend.modules.ontology.schema_refiner.service as svc
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.schema_refiner import (
    EntityTypeProposal,
    InvalidProposalError,
    RefinementProposal,
    RelationshipConsolidation,
    validate_proposal,
)

pytestmark = pytest.mark.unit


class _Agent:
    api_key = "sk-test-sentinel-not-real"
    base_url = "https://api.example.com/v1"
    model = "test-model"
    provider = "openai"


def _entity(session: Session, project: Project, name: str, **kw: Any) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
            **kw,
        )
    )


def _relationship(session: Session, project: Project, name: str, **kw: Any) -> None:
    session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
            from_entity_type="person",
            to_entity_type="organization",
            cardinality="many_to_many",
            **kw,
        )
    )


def _seed(session: Session, project: Project) -> None:
    _entity(session, project, "organization")
    _entity(session, project, "place")
    _entity(session, project, "person")
    _entity(session, project, "parish")
    _entity(session, project, "campaign")
    _entity(session, project, "operator")
    _entity(session, project, "web_page")
    _entity(session, project, "church_staff_member")
    _relationship(session, project, "employed_by")
    _relationship(session, project, "staff_member_of")
    session.flush()


_CANNED = {
    "entity_types": [
        {"name": "organization", "disposition": "world", "parent_type": None, "rationale": "root"},
        {"name": "place", "disposition": "world", "parent_type": None, "rationale": "root"},
        {"name": "person", "disposition": "world", "parent_type": None, "rationale": "root"},
        {
            "name": "parish",
            "disposition": "world",
            "parent_type": "organization",
            "rationale": "rigid org subtype",
        },
        {"name": "campaign", "disposition": "operational", "rationale": "private process"},
        {"name": "operator", "disposition": "operational", "rationale": "system user"},
        {"name": "web_page", "disposition": "world", "rationale": "provenance"},
        {
            "name": "church_staff_member",
            "disposition": "demote_to_attribute",
            "attribute_on": "person",
            "attribute_name": "role_title",
            "implies_relationship": True,
            "rationale": "anti-rigid role",
        },
    ],
    "relationship_consolidations": [
        {
            "deprecate": "staff_member_of",
            "into": "employed_by",
            "as_alias": True,
            "rationale": "synonym",
        }
    ],
}


def _install_llm(monkeypatch: pytest.MonkeyPatch, response: str) -> None:
    monkeypatch.setattr(svc, "_get_agent", lambda _session: _Agent())

    async def _fake_complete(*, agent: Any, prompt: str) -> str:
        return response

    monkeypatch.setattr(svc, "_complete", _fake_complete)


# ---------------------------------------------------------------------------
# propose
# ---------------------------------------------------------------------------


def test_propose_parses_wellformed_response(
    monkeypatch: pytest.MonkeyPatch, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    _install_llm(monkeypatch, json.dumps(_CANNED))

    proposal = asyncio.run(svc.propose(db_session, project))

    assert proposal.fallback_reason is None
    dispositions = {e.name: e.disposition for e in proposal.entity_types}
    assert dispositions["parish"] == "world"
    assert dispositions["campaign"] == "operational"
    assert dispositions["operator"] == "operational"
    assert dispositions["web_page"] == "world"
    assert dispositions["church_staff_member"] == "demote_to_attribute"
    parish = next(e for e in proposal.entity_types if e.name == "parish")
    assert parish.parent_type == "organization"
    demote = next(e for e in proposal.entity_types if e.name == "church_staff_member")
    assert demote.attribute_on == "person"
    assert demote.attribute_name == "role_title"
    assert demote.implies_relationship is True
    assert len(proposal.relationship_consolidations) == 1


def test_propose_no_agent_returns_fallback_reason(
    monkeypatch: pytest.MonkeyPatch, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)

    def _raise(_session: Session) -> Any:
        raise svc._NoAgentError("no agent")

    monkeypatch.setattr(svc, "_get_agent", _raise)

    proposal = asyncio.run(svc.propose(db_session, project))
    assert proposal.entity_types == []
    assert proposal.fallback_reason is not None
    assert "no active llm agent" in proposal.fallback_reason.lower()


def test_propose_non_json_returns_fallback_reason(
    monkeypatch: pytest.MonkeyPatch, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    _install_llm(monkeypatch, "I refuse to answer in JSON.")

    proposal = asyncio.run(svc.propose(db_session, project))
    assert proposal.fallback_reason is not None
    assert proposal.entity_types == []


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------


def _canned_proposal() -> RefinementProposal:
    return RefinementProposal(
        entity_types=[
            EntityTypeProposal("parish", "world", "r", parent_type="organization"),
            EntityTypeProposal("campaign", "operational", "r"),
            EntityTypeProposal("operator", "operational", "r"),
            EntityTypeProposal("web_page", "world", "r"),
            EntityTypeProposal(
                "church_staff_member",
                "demote_to_attribute",
                "r",
                attribute_on="person",
                attribute_name="role_title",
                implies_relationship=True,
            ),
        ],
        relationship_consolidations=[
            RelationshipConsolidation("staff_member_of", "employed_by", True, "r")
        ],
    )


def _by_name(session: Session, project: Project) -> dict[str, EntityTypeDefinition]:
    from backend.modules.ontology.schema_refiner.validation import entity_types_by_name

    return entity_types_by_name(session, project, include_deprecated=True)


def test_apply_writes_reclassification_demotion_and_consolidation(
    db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    actor = uuid.uuid4()

    result = svc.apply(db_session, project, _canned_proposal(), actor)
    db_session.flush()

    types = _by_name(db_session, project)
    assert types["parish"].stratum == "world"
    assert types["parish"].parent_type == "organization"
    assert types["campaign"].stratum == "operational"
    assert types["operator"].stratum == "operational"
    assert types["web_page"].stratum == "world"

    # Demotion: role type deprecated, attribute materialized on the target,
    # and the mapping recorded for re-classification/binding to honor.
    staff = types["church_staff_member"]
    assert staff.deprecated_at is not None
    marker = staff.operational_config["schema_refiner"]
    assert marker["change"] == "demote"
    assert marker["applied_by"] == str(actor)
    assert marker["demoted_to_attribute"] == {
        "on": "person",
        "attribute": "role_title",
        "implies_relationship": True,
    }
    person_props = {p["name"] for p in types["person"].properties}
    assert "role_title" in person_props

    # Relationship consolidation.
    from backend.modules.ontology.schema_refiner.validation import (
        relationship_types_by_name,
    )

    rels = relationship_types_by_name(db_session, project, include_deprecated=True)
    assert rels["staff_member_of"].deprecated_at is not None
    assert "staff_member_of" in rels["employed_by"].predicate_aliases

    actions = {o.name: o.action for o in result.entity_types}
    assert actions["parish"] == "reclassified"
    assert actions["church_staff_member"] == "demoted"
    assert result.relationships[0].action == "consolidated"


def test_apply_is_idempotent(db_session: Session, project: Project) -> None:
    _seed(db_session, project)
    proposal = _canned_proposal()

    svc.apply(db_session, project, proposal, uuid.uuid4())
    db_session.flush()

    second = svc.apply(db_session, project, proposal, uuid.uuid4())
    db_session.flush()

    assert all(o.action == "unchanged" for o in second.entity_types)
    assert all(o.action == "unchanged" for o in second.relationships)

    # The attribute was not duplicated and the survivor alias not doubled.
    types = _by_name(db_session, project)
    role_titles = [p for p in types["person"].properties if p["name"] == "role_title"]
    assert len(role_titles) == 1
    from backend.modules.ontology.schema_refiner.validation import (
        relationship_types_by_name,
    )

    rels = relationship_types_by_name(db_session, project, include_deprecated=True)
    assert rels["employed_by"].predicate_aliases.count("staff_member_of") == 1


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------


def test_validate_rejects_missing_parent(
    db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    proposal = RefinementProposal(
        entity_types=[
            EntityTypeProposal("parish", "world", "r", parent_type="does_not_exist")
        ]
    )
    with pytest.raises(InvalidProposalError, match="does_not_exist"):
        validate_proposal(db_session, project, proposal)


def test_validate_rejects_cross_stratum_parent(
    db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    # parish (world) parented onto campaign, which the same proposal places in
    # the operational stratum -- a world subtype's parent must be world.
    proposal = RefinementProposal(
        entity_types=[
            EntityTypeProposal("parish", "world", "r", parent_type="campaign"),
            EntityTypeProposal("campaign", "operational", "r"),
        ]
    )
    with pytest.raises(InvalidProposalError, match="stratum"):
        validate_proposal(db_session, project, proposal)


def test_validate_rejects_cycle(db_session: Session, project: Project) -> None:
    _seed(db_session, project)
    proposal = RefinementProposal(
        entity_types=[
            EntityTypeProposal("parish", "world", "r", parent_type="organization"),
            EntityTypeProposal("organization", "world", "r", parent_type="parish"),
        ]
    )
    with pytest.raises(InvalidProposalError, match="cycle"):
        validate_proposal(db_session, project, proposal)


def test_validate_rejects_demote_onto_demoted(
    db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    proposal = RefinementProposal(
        entity_types=[
            EntityTypeProposal(
                "church_staff_member",
                "demote_to_attribute",
                "r",
                attribute_on="parish",
                attribute_name="role",
            ),
            EntityTypeProposal(
                "parish",
                "demote_to_attribute",
                "r",
                attribute_on="person",
                attribute_name="parish_name",
            ),
        ]
    )
    with pytest.raises(InvalidProposalError, match="itself being demoted"):
        validate_proposal(db_session, project, proposal)
