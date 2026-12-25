"""Recovery compares retained entity values without mutating existing records."""

import uuid
from copy import deepcopy
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.projection.contract import AssetSelection, ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.recovery_checkpoint import (
    read_retained_binding_page,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_entities import (
    verify_retained_entity_page,
)
from backend.tests.integration.pipelines.test_recovery_checkpoint import prepared

pytestmark = pytest.mark.integration


def seed_values(session, project, monkeypatch):
    args, contribution, _, _ = prepared(session, project, monkeypatch)
    table, mapping = args["table"], args["mapping"]
    entity = session.get(Entity, contribution.entity_id)
    envelope = ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        source=AssetSelection(asset_kind="datatable", asset_id=table.id),
        projector_id="tabular.recovery-test",
        write_scope="entities",
    )
    validation = MappingValidation(
        entity_type="person",
        identity_columns=list(contribution.identity_values),
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation="time_series",
        time_series_properties=[{"property": "score"}],
    )
    entity.canonical_name = " / ".join(str(v) for v in contribution.identity_values.values())
    entity.aliases = [entity.canonical_name]
    entity.properties = {
        "score": 3,
        "additional_fact": "keep this",
        "_tabular": {
            "mapping_id": str(mapping.id),
            "datatable_id": str(table.id),
            "source_transaction_id": "earlier-identical-source",
            "row_key": contribution.row_key,
            "identity": contribution.identity_values,
            "time_series_properties": ["score"],
        },
    }
    entity.entity_type = "person"
    entity.source_mapping_id = mapping.id
    entity.source_identity_key = contribution.row_key
    entity.source_asset_kind = "datatable"
    entity.source_asset_id = table.id
    entity.projector_id = envelope.projector_id
    entity.write_scope = envelope.write_scope
    entity.confidence = envelope.confidence
    entity.review_status = "accepted"
    entity.context_summary = "Existing source summary"
    entity.output_locator = {"properties": ["_tabular", "canonical_name"]}
    session.add(entity)
    session.commit()
    page = read_retained_binding_page(session, **args)
    return dict(
        page=page,
        mapping=mapping,
        table=table,
        validation=validation,
        projection_envelope=envelope,
        check_cancel=lambda: None,
    ), entity


def test_values_verified_without_rewriting_entity(db_session, project, monkeypatch):
    args, entity = seed_values(db_session, project, monkeypatch)
    query = text("SELECT to_jsonb(e), ctid::text FROM entities e WHERE id=:id")
    before = db_session.execute(query, {"id": entity.id}).one()
    assert verify_retained_entity_page(db_session, **args) == 1
    db_session.commit()
    assert db_session.execute(query, {"id": entity.id}).one() == before


@pytest.mark.parametrize(
    "damage",
    [
        "shadow",
        "name",
        "aliases",
        "type",
        "mapping",
        "locator",
        "archive",
        "boolean",
    ],
)
def test_incorrect_entity_values_are_refused_without_repair(
    db_session, project, monkeypatch, damage
):
    args, entity = seed_values(db_session, project, monkeypatch)
    if damage in {"shadow", "boolean"}:
        entity.properties = {**entity.properties, "score": True if damage == "boolean" else 4}
    if damage == "boolean":
        args["page"].rows[0]["payload"]["__lodge_prepared_time_series_shadows_v1"]["score"] = 1
    elif damage == "name":
        entity.canonical_name = "Changed"
    elif damage == "aliases":
        entity.aliases = []
    elif damage == "type":
        entity.entity_type = "organization"
    elif damage == "mapping":
        entity.source_mapping_id = None
    elif damage == "locator":
        entity.output_locator = {"properties": ["wrong"]}
    elif damage == "archive":
        entity.archived_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    # The value proof must catch corruption even when its current revision was
    # observed by the binding pass; a timestamp-only comparison is insufficient.
    args["page"].rows[0]["entity_revision"] = entity.updated_at
    before = deepcopy(entity.model_dump())
    with pytest.raises(ValueError, match="values differ"):
        verify_retained_entity_page(db_session, **args)
    assert entity.model_dump() == before
    assert not db_session.dirty


def test_concurrent_entity_change_invalidates_page(db_session, project, monkeypatch):
    args, entity = seed_values(db_session, project, monkeypatch)
    db_session.commit()
    with Session(db_session.get_bind()) as other:
        other.execute(
            text("UPDATE entities SET updated_at=updated_at+interval '1 second' WHERE id=:id"),
            {"id": entity.id},
        )
        other.commit()
    with pytest.raises(ValueError, match="revision changed"):
        verify_retained_entity_page(db_session, **args)


def test_resolution_archived_member_is_verified_without_reviving(db_session, project, monkeypatch):
    from backend.models.knowledge.identity_resolution import (
        EntityGraphRevision,
        EntityGraphRevisionMembership,
    )

    args, entity = seed_values(db_session, project, monkeypatch)
    canonical = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Canonical record",
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
    )
    db_session.add_all([canonical, revision])
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=entity.id,
            membership_status="merged",
        )
    )
    entity.archived_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    args["page"].rows[0]["entity_revision"] = entity.updated_at
    assert verify_retained_entity_page(db_session, **args) == 1
    assert entity.archived_at is not None and not db_session.dirty


def test_merged_branch_label_is_main_owned(db_session, project, monkeypatch):
    from backend.tests.support.main_membership import create_branch, join_main

    args, entity = seed_values(db_session, project, monkeypatch)
    branch = create_branch(db_session, project, "Retained entity output")
    join_main(db_session, project, branch)
    db_session.execute(
        text("UPDATE entities SET project_branch_id=:branch WHERE id=:id"),
        {"branch": branch.id, "id": entity.id},
    )
    db_session.commit()
    assert verify_retained_entity_page(db_session, **args) == 1
    assert entity.project_branch_id == branch.id
