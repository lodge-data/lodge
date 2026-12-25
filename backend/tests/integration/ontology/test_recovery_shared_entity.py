"""Recovery preserves shared owners and rejects damaged ownership witnesses."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.materialization.recovery_entities import (
    verify_bound_entity_rows,
)
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    tabular_entity_projector_id,
    tabular_entity_write_scope,
)
from backend.tests.integration.ontology.test_recovery_entity_values import seed_values

pytestmark = pytest.mark.integration


def shared_values(session, project, monkeypatch):
    args, entity = seed_values(session, project, monkeypatch)
    mapping = args["mapping"]
    contribution = session.exec(
        select(EntityTabularContribution).where(EntityTabularContribution.mapping_id == mapping.id)
    ).one()
    mapping.mapping_config = {
        **mapping.mapping_config,
        "entity_type": "person",
        "identity_columns": list(contribution.identity_values),
        "aggregation": "time_series",
        "row_filter": {"isoffense": False},
    }
    session.add(mapping)
    session.flush()
    session.refresh(mapping)
    owner = TabularOntologyMapping(
        **{
            **mapping.model_dump(),
            "id": uuid.uuid4(),
            "version": mapping.version + 1,
            "mapping_config": {**mapping.mapping_config, "row_filter": {"isoffense": True}},
        }
    )
    session.add(owner)
    session.flush()
    session.refresh(contribution)
    witness = EntityTabularContribution(
        **{
            **contribution.model_dump(),
            "id": uuid.uuid4(),
            "mapping_id": owner.id,
            "source_transaction_id": args["table"].live_transaction_id,
            "source_columns": {**contribution.identity_values, "isoffense": True},
        }
    )
    session.add(witness)
    entity.source_mapping_id = owner.id
    entity.projector_id = tabular_entity_projector_id(owner.id)
    entity.write_scope = tabular_entity_write_scope(owner.id, entity.entity_type)
    entity.canonical_name = "Preserved owner name"
    entity.properties = {
        **entity.properties,
        "score": 999,
        "_tabular": {**entity.properties["_tabular"], "mapping_id": str(owner.id)},
    }
    session.add(entity)
    session.commit()
    session.refresh(entity)
    args["page"].rows[0]["entity_revision"] = entity.updated_at
    return args, entity, owner, witness


@pytest.mark.parametrize(
    "damage",
    [
        None,
        "filter",
        "status",
        "type",
        "identity",
        "transaction",
        "provenance",
        "missing",
        "duplicate",
        "owner_tenant",
        "witness_tenant",
        "owner_branch",
        "witness_branch",
        "source_filter",
    ],
)
def test_shared_owner_values_are_preserved_only_with_valid_witness(
    db_session, project, monkeypatch, damage
):
    args, entity, owner, witness = shared_values(db_session, project, monkeypatch)
    if damage == "filter":
        owner.mapping_config = {**owner.mapping_config, "row_filter": {"isoffense": False}}
    elif damage == "status":
        owner.status = "superseded"
    elif damage == "type":
        owner.mapping_config = {**owner.mapping_config, "entity_type": "organization"}
    elif damage == "identity":
        witness.identity_values = {"wrong": 123}
    elif damage == "transaction":
        witness.source_transaction_id = None
    elif damage == "provenance":
        entity.projector_id = "wrong"
    elif damage in {"owner_tenant", "witness_tenant"}:
        target = owner if damage == "owner_tenant" else witness
        target.tenant_id = uuid.uuid4()
    elif damage in {"owner_branch", "witness_branch"}:
        from backend.tests.support.main_membership import create_branch

        branch = create_branch(db_session, project, "Unmerged owner")
        target = owner if damage == "owner_branch" else witness
        db_session.execute(
            text(f"UPDATE {target.__tablename__} SET project_branch_id=:branch WHERE id=:id"),
            {"branch": branch.id, "id": target.id},
        )
        db_session.expire(target)
    elif damage == "source_filter":
        from sqlalchemy.orm.attributes import flag_modified

        witness.source_columns = {**witness.source_columns, "isoffense": 1}
        flag_modified(witness, "source_columns")
    elif damage == "missing":
        db_session.delete(witness)
    elif damage == "duplicate":
        db_session.refresh(witness)
        db_session.add(EntityTabularContribution(**{**witness.model_dump(), "id": uuid.uuid4()}))
    db_session.commit()
    db_session.refresh(entity)
    args["page"].rows[0]["entity_revision"] = entity.updated_at
    query = text("SELECT to_jsonb(e), ctid::text FROM entities e WHERE id=:id")
    before = db_session.execute(query, {"id": entity.id}).one()
    pins = {}
    call = {k: v for k, v in args.items() if k != "page"}
    call.update(rows=args["page"].rows, identity_field="identity_filter", shared_owner_pins=pins)
    if damage:
        with pytest.raises(ValueError, match="Shared entity"):
            verify_bound_entity_rows(db_session, **call)
    else:
        result = verify_bound_entity_rows(db_session, **call)
        assert entity.id in result
        assert pins == {entity.id: {"mapping_id": owner.id, "contribution_id": witness.id}}
    assert not db_session.dirty
    db_session.commit()
    assert db_session.execute(query, {"id": entity.id}).one() == before
