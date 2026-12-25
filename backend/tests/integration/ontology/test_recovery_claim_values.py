"""Retained claims must match canonical source evidence with exact multiplicity."""

import uuid
from copy import deepcopy
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    add_source_defined_identifier_claims_for_row,
    compile_tabular_identifier_claim_specs,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_claims import (
    verify_retained_claim_page,
)
from backend.tests.integration.ontology.test_recovery_entity_values import seed_values
from backend.tests.support.owner_privileges import detach_claim_tenant

pytestmark = pytest.mark.integration


def seed_claim(session, project, monkeypatch):
    args, entity = seed_values(session, project, monkeypatch)
    mapping = args["mapping"]
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id, name="recovery_player_id", display_name="Recovery player"
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "entity_type": "person",
        "identity_resolution": {
            "enabled": True,
            "identifier_claims": [
                {"namespace": namespace.name, "column": "playerid", "confidence": 1.0},
            ],
        },
    }
    session.add_all([namespace, mapping])
    session.flush()
    row = args["page"].rows[0]
    values = []
    add_source_defined_identifier_claims_for_row(
        session,
        specs=compile_tabular_identifier_claim_specs(mapping.mapping_config),
        namespaces={namespace.name: namespace},
        row=row["payload"],
        entity=entity,
        contribution={
            "id": row["contribution_id"],
            "mapping_id": mapping.id,
            "row_key": row["row_key"],
            "identity_values": row["identity_filter"],
            "source_transaction_id": args["table"].live_transaction_id,
        },
        projection_envelope=args["projection_envelope"],
        pending_values=values,
    )
    claim = EntityIdentifierClaim(**{**values[0], "projection_run_id": None})
    key = TabularMaterializationRunKey(
        run_id=row["run_id"],
        generation=row["generation"],
        kind="identifier_claim_id",
        key=str(claim.id),
        is_new=False,
    )
    session.add_all([claim, key])
    session.commit()
    session.refresh(claim)
    return (
        {key: value for key, value in args.items() if key != "validation"}
        | {
            "plan": {
                "checkpoint_run_id": str(row["run_id"]),
                "scratch_generation": str(row["generation"]),
            },
        },
        claim,
        key,
        namespace,
    )


def test_claims_verified_without_writes(db_session, project, monkeypatch):
    args, claim, _, _ = seed_claim(db_session, project, monkeypatch)
    query = text("SELECT to_jsonb(i), ctid::text FROM entity_identifier_claims i WHERE id=:id")
    before = db_session.execute(query, {"id": claim.id}).one()
    result = verify_retained_claim_page(db_session, **args)
    assert len(result) == 1 and result[0][0] == str(claim.id)
    db_session.commit()
    assert db_session.execute(query, {"id": claim.id}).one() == before


@pytest.mark.parametrize(
    "damage",
    [
        "raw",
        "normalized",
        "confidence",
        "locator",
        "metadata",
        "scope",
        "type",
        "source",
        "revoked",
        "missing_key",
        "namespace",
        "duplicate",
    ],
)
def test_claim_mismatches_cannot_be_certified(db_session, project, monkeypatch, damage):
    args, claim, key, namespace = seed_claim(db_session, project, monkeypatch)
    if damage == "raw":
        claim.raw_value = "wrong"
    elif damage == "normalized":
        claim.normalized_value = "wrong"
    elif damage == "confidence":
        claim.confidence = 0.5
    elif damage == "locator":
        claim.source_locator = {}
    elif damage == "metadata":
        claim.metadata_json = {**claim.metadata_json, "source_column": "wrong"}
    elif damage == "scope":
        detach_claim_tenant(db_session, claim)
    elif damage == "type":
        claim.entity_type_name = "organization"
    elif damage == "source":
        claim.source_asset_kind = "document"
    elif damage == "revoked":
        claim.revoked_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    elif damage == "missing_key":
        db_session.delete(key)
    elif damage == "namespace":
        namespace.active = False
        db_session.add(namespace)
    elif damage == "duplicate":
        duplicate = EntityIdentifierClaim(**{**claim.model_dump(), "id": uuid.uuid4()})
        db_session.add(duplicate)
        db_session.add(
            TabularMaterializationRunKey(
                run_id=key.run_id,
                generation=key.generation,
                kind=key.kind,
                key=str(duplicate.id),
                is_new=False,
            )
        )
    db_session.add(claim)
    db_session.commit()
    db_session.refresh(claim)
    before = deepcopy(claim.model_dump())
    with pytest.raises(ValueError):
        verify_retained_claim_page(db_session, **args)
    assert claim.model_dump() == before and not db_session.dirty


def test_unknown_explicit_namespace_does_not_seed_registry(db_session, project, monkeypatch):
    args, _, _, _ = seed_claim(db_session, project, monkeypatch)
    mapping = args["mapping"]
    config = deepcopy(mapping.mapping_config)
    config["identity_resolution"]["identifier_claims"][0]["namespace"] = "absent_recovery_id"
    mapping.mapping_config = config
    db_session.add(mapping)
    db_session.commit()
    with pytest.raises(ValueError, match="namespace is missing"):
        verify_retained_claim_page(db_session, **args)
    assert (
        db_session.execute(
            text("SELECT count(*) FROM identity_namespaces WHERE name='absent_recovery_id'")
        ).scalar_one()
        == 0
    )


@pytest.mark.parametrize(
    "damage", [None, "value", "tenant", "duplicate", "missing", "namespace", "locator"]
)
def test_current_claims_use_source_bindings_without_checkpoint_keys(
    db_session, project, monkeypatch, damage
):
    from backend.modules.ontology.tabular_mapping.materialization.recovery_claims import (
        verify_current_claim_bindings,
    )

    args, claim, key, namespace = seed_claim(db_session, project, monkeypatch)
    db_session.delete(key)
    if damage == "value":
        claim.normalized_value = "wrong"
    elif damage == "tenant":
        detach_claim_tenant(db_session, claim)
    elif damage == "duplicate":
        db_session.add(EntityIdentifierClaim(**{**claim.model_dump(), "id": uuid.uuid4()}))
    elif damage == "missing":
        claim.revoked_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    elif damage == "namespace":
        namespace.active = False
        db_session.add(namespace)
    elif damage == "locator":
        claim.source_locator = {}
    db_session.add(claim)
    db_session.commit()
    row = dict(args["page"].rows[0])
    row["identity_values"] = row.pop("identity_filter")
    row.pop("run_id")
    row.pop("generation")
    query = text("SELECT to_jsonb(i), ctid::text FROM entity_identifier_claims i WHERE id=:id")
    before = db_session.execute(query, {"id": claim.id}).one()
    db_session.refresh(claim)
    kwargs = {k: v for k, v in args.items() if k not in {"page", "plan"}}
    if damage:
        with pytest.raises(ValueError):
            verify_current_claim_bindings(db_session, rows=(row,), **kwargs)
    else:
        result = verify_current_claim_bindings(db_session, rows=(row,), **kwargs)
        assert result == ((str(claim.id), claim.updated_at.isoformat()),)
    db_session.commit()
    assert db_session.execute(query, {"id": claim.id}).one() == before
