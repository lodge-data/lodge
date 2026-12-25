"""Materialization revokes generic claims its located claims supersede, per batch."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.identifiers.cleanup import (
    SHADOW_REVOKED_REASON,
    unlocated_shadow_claims_sql,
)
from backend.tests.integration.tabular.test_tabular_materialization_identifier_claim_reruns import (
    _ROWS,
    _claims,
    _materialize,
    _patch_rows,
    _plan_nodes,
    claim_mapping,  # noqa: F401 - pytest fixture
)

_SHADOW_ROWS = 20_000
_PROBE_TABLE = "tmp_identifier_shadow_plan_probe"


def _shadow_claim(located: EntityIdentifierClaim, *, normalized_value: str) -> dict:
    return {
        "id": uuid.uuid4(),
        "tenant_id": located.tenant_id,
        "project_id": located.project_id,
        "entity_id": located.entity_id,
        "entity_type_name": located.entity_type_name,
        "namespace_id": located.namespace_id,
        "namespace_name": located.namespace_name,
        "normalized_value": normalized_value,
    }


def _insert_shadow(session: Session, values: dict) -> None:
    session.execute(
        text(
            """
            INSERT INTO entity_identifier_claims (
              id, created_at, updated_at, tenant_id, project_id, entity_id,
              entity_type_name, namespace_id, namespace_name, raw_value,
              normalized_value, confidence, validation_status, metadata_json
            ) VALUES (
              :id, now(), now(), :tenant_id, :project_id, :entity_id,
              :entity_type_name, :namespace_id, :namespace_name, :normalized_value,
              :normalized_value, 1.0, 'valid',
              '{"source": "entity.properties.contract_identity"}'::jsonb
            )
            """
        ),
        values,
    )


def test_rerun_revokes_only_shadows_of_its_located_claims(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    claim_mapping,  # noqa: F811
) -> None:
    mapping, table = claim_mapping
    _patch_rows(monkeypatch, {table.id: _ROWS})
    _materialize(db_session, project, mapping, table)
    located = _claims(db_session, project)[0]
    shadow = _shadow_claim(located, normalized_value=located.normalized_value)
    unrelated = _shadow_claim(located, normalized_value="not-a-source-value")
    _insert_shadow(db_session, shadow)
    _insert_shadow(db_session, unrelated)
    # Changed claim evidence sends the located claim back through the merge;
    # an identical rerun reuses it untouched and writes nothing.
    config = dict(mapping.mapping_config)
    identity_resolution = dict(config["identity_resolution"])
    specs = [dict(spec) for spec in identity_resolution["identifier_claims"]]
    specs[0]["confidence"] = 0.75
    identity_resolution["identifier_claims"] = specs
    config["identity_resolution"] = identity_resolution
    mapping.mapping_config = config
    flag_modified(mapping, "mapping_config")
    db_session.add(mapping)
    db_session.commit()

    _materialize(db_session, project, mapping, table)

    by_id = {claim.id: claim for claim in _claims(db_session, project)}
    assert by_id[shadow["id"]].revoked_at is not None
    assert by_id[shadow["id"]].metadata_json["revoked_reason"] == SHADOW_REVOKED_REASON
    assert by_id[unrelated["id"]].revoked_at is None
    assert by_id[located.id].revoked_at is None


def test_shadow_probe_follows_the_batch_not_the_project(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    claim_mapping,  # noqa: F811
) -> None:
    """Many unrelated shadows in the project never turn the probe into a scan."""

    mapping, table = claim_mapping
    _patch_rows(monkeypatch, {table.id: _ROWS})
    _materialize(db_session, project, mapping, table)
    located = _claims(db_session, project)[0]
    db_session.execute(
        text(
            """
            INSERT INTO entity_identifier_claims (
              id, created_at, updated_at, tenant_id, project_id, entity_id,
              entity_type_name, namespace_id, namespace_name, raw_value,
              normalized_value, confidence, validation_status, metadata_json
            )
            SELECT gen_random_uuid(), now(), now(), :tenant_id, :project_id,
                   :entity_id, :entity_type_name, :namespace_id,
                   :namespace_name, 'S' || value::text, 'S' || value::text, 1.0,
                   'valid', CAST(:metadata_json AS jsonb)
            FROM generate_series(1, :rows) value
            """
        ),
        {
            "tenant_id": located.tenant_id,
            "project_id": located.project_id,
            "entity_id": located.entity_id,
            "entity_type_name": located.entity_type_name,
            "namespace_id": located.namespace_id,
            "namespace_name": located.namespace_name,
            "metadata_json": json.dumps({"source": "entity.properties.contract_identity"}),
            "rows": _SHADOW_ROWS,
        },
    )
    analyze_table(db_session, "entity_identifier_claims")
    db_session.execute(
        text(
            f"CREATE TEMPORARY TABLE {_PROBE_TABLE} ON COMMIT DROP AS "
            "SELECT * FROM entity_identifier_claims WHERE id = :id"
        ),
        {"id": located.id},
    )
    db_session.execute(text(f"ANALYZE {_PROBE_TABLE}"))
    shadow_sql = unlocated_shadow_claims_sql(
        live_relation=_PROBE_TABLE,
        owner_predicate="TRUE",
    )
    plan = db_session.execute(text(f"EXPLAIN (FORMAT JSON) {shadow_sql}")).scalar_one()
    nodes = list(_plan_nodes(plan[0]["Plan"]))
    assert any(
        node.get("Relation Name") == "entity_identifier_claims"
        and node.get("Node Type") in {"Index Scan", "Index Only Scan", "Bitmap Heap Scan"}
        for node in nodes
    ), json.dumps(plan, indent=2)
    assert not any(
        node.get("Relation Name") == "entity_identifier_claims"
        and node.get("Node Type") == "Seq Scan"
        for node in nodes
    ), json.dumps(plan, indent=2)
