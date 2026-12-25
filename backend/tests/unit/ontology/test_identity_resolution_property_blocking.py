from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    _blocked_candidate_pairs_from_db,
)
from backend.modules.ontology.identity_resolution.types_identifiers import pair_key


def test_contract_property_rules_add_normalized_candidate_blocks(
    db_session: Session,
    project: Project,
) -> None:
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Fernwell Farms USA",
        aliases=[],
        properties={"street_address": "1511 East 4th Street"},
        mention_count=1,
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Fernwell Farms",
        aliases=[],
        properties={"street_address": "1511 E 4TH ST"},
        mention_count=1,
    )
    db_session.add_all([left, right])
    db_session.commit()

    result = _blocked_candidate_pairs_from_db(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        weak_namespaces=set(),
        cannot_link_rules=[
            {
                "kind": "conflicting_property",
                "path": ["street_address"],
                "normalization": "address",
                "blocking": True,
            }
        ],
        max_block_size=20,
        max_candidate_pairs=100,
    )

    assert result.pair_keys == [pair_key(left.id, right.id)]
    assert result.stats["property_blocks"] == 1


def test_properties_do_not_block_without_a_contract_rule(
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=name,
            aliases=[],
            properties={"street_address": "10 Main Street"},
            mention_count=1,
        )
        for name in ("Alpha Foods", "Beta Foods")
    ]
    db_session.add_all(entities)
    db_session.commit()

    result = _blocked_candidate_pairs_from_db(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        weak_namespaces=set(),
        cannot_link_rules=[
            {
                "kind": "conflicting_property",
                "path": ["street_address"],
                "normalization": "address",
                "blocking": False,
            }
        ],
        max_block_size=20,
        max_candidate_pairs=100,
    )

    assert result.pair_keys == []
    assert result.stats["property_blocks"] == 0
