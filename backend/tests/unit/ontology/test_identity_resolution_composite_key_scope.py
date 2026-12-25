"""Composite-key shape, scope defaults, run-report reach and resync survival."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.api.admin_entity.resolution_run_reads import run_to_read
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.contract_admin import (
    create_resolution_contract,
)
from backend.modules.ontology.identity_resolution.types import (
    composite_key_matches_across_sources,
    normalize_composite_key_config,
)

_SHAPE = "Expected composite_key_config shape"
_ENTITY_TYPE = "customer"


def _keys(*keys: dict[str, Any]) -> dict[str, Any]:
    return {"keys": list(keys)}


# ---------------------------------------------------------------- shape errors


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (["not", "an", "object"], "composite_key_config must be an object"),
        ({"key": []}, r"unknown fields \['key'\]"),
        ({"keys": {"name": "x"}}, "composite_key_config.keys must be a list"),
        ({"keys": ["email"]}, r"composite_key_config.keys\[0\] must be an object"),
        (
            _keys({"name": "email_key", "columns": ["email"]}),
            "columns is the tabular mapping form",
        ),
        (_keys({"name": "email_key"}), "requires a non-empty components list"),
        (
            _keys({"name": "email_key", "components": [{"kind": "email"}]}),
            r"components\[0\] kind 'email' is unknown",
        ),
        (
            _keys({"name": "email_key", "components": [{"kind": "identifier"}]}),
            "identifier component requires a namespace",
        ),
        (
            _keys({"name": "name_key", "components": [{"kind": "property"}]}),
            "property component requires a path",
        ),
        (
            _keys(
                {
                    "name": "name_key",
                    "components": [{"kind": "property", "field": "full_name"}],
                }
            ),
            r"components\[0\] has unknown fields \['field'\]",
        ),
        (
            _keys(
                {
                    "name": "name_key",
                    "scope": "global",
                    "components": [{"kind": "property", "path": "full_name"}],
                }
            ),
            "scope 'global' is unknown",
        ),
    ],
)
def test_composite_key_errors_name_the_problem_and_the_expected_shape(
    config: Any, message: str
) -> None:
    with pytest.raises(ir.InvalidResolutionContractError, match=message) as raised:
        normalize_composite_key_config(config)
    assert _SHAPE in str(raised.value)


def test_row_fact_contract_without_a_key_quotes_the_shape() -> None:
    with pytest.raises(ir.InvalidResolutionContractError) as raised:
        ir.validate_resolution_contract(
            entity_type_name="regulatory_submission",
            hard_identifier_namespaces=[],
            weak_identifier_namespaces=[],
            strategy="deterministic_only",
        )
    assert _SHAPE in str(raised.value)


# --------------------------------------------------------------- scope rules


def test_omitted_scope_on_shared_fields_matches_across_sources() -> None:
    config = normalize_composite_key_config(
        _keys(
            {
                "name": "email_and_name",
                "components": [
                    {"kind": "identifier", "namespace": "email"},
                    {"kind": "property", "path": "full_name"},
                ],
            },
            {"name": "email_only", "components": [{"kind": "identifier", "namespace": "email"}]},
        )
    )
    first, second = config["keys"]
    assert first["scope"] == "project"
    assert [component["kind"] for component in first["components"]] == ["identifier", "property"]
    assert second["scope"] == "project"
    assert composite_key_matches_across_sources(first)
    assert composite_key_matches_across_sources(second)


def test_omitted_scope_with_a_per_source_component_is_source_asset() -> None:
    (key,) = normalize_composite_key_config(
        _keys({"name": "row", "components": [{"kind": "source_locator", "path": "row_id"}]})
    )["keys"]
    assert key["scope"] == "source_asset"
    assert key["components"][0] == {"kind": "source_asset_id"}
    assert not composite_key_matches_across_sources(key)


def test_stated_source_asset_scope_is_enforced_by_a_source_asset_id_component() -> None:
    (key,) = normalize_composite_key_config(
        _keys(
            {
                "name": "local_id",
                "scope": "source_asset",
                "components": [{"kind": "property", "path": "member_id"}],
            }
        )
    )["keys"]
    assert key["components"] == [
        {"kind": "source_asset_id"},
        {"kind": "property", "path": ["member_id"]},
    ]
    # Normalizing the stored form again is a fixed point.
    assert normalize_composite_key_config({"keys": [key]})["keys"] == [key]


def test_project_scope_with_a_per_source_component_does_not_claim_cross_source_reach() -> None:
    (key,) = normalize_composite_key_config(
        _keys(
            {
                "name": "contradiction",
                "scope": "project",
                "components": [
                    {"kind": "source_asset_id"},
                    {"kind": "property", "path": "member_id"},
                ],
            }
        )
    )["keys"]
    assert key["scope"] == "project"
    assert not composite_key_matches_across_sources(key)


def test_source_asset_component_counts_toward_the_component_limit() -> None:
    components = [{"kind": "property", "path": f"field_{index}"} for index in range(8)]
    with pytest.raises(ir.InvalidResolutionContractError, match="adds source_asset_id"):
        normalize_composite_key_config(
            _keys({"name": "wide", "scope": "source_asset", "components": components})
        )
    (key,) = normalize_composite_key_config(
        _keys({"name": "wide", "scope": "project", "components": components})
    )["keys"]
    assert len(key["components"]) == 8


# ------------------------------------------------------- run report and matching


def _table(session: Session, project: Project) -> DataTable:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"customers {uuid.uuid4().hex[:8]}",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "email", "type": "TEXT"}],
        row_count=0,
        source_filename="customers.csv",
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _customer(project: Project, *, table: DataTable, name: str, email: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=_ENTITY_TYPE,
        canonical_name=name,
        aliases=[],
        properties={"contact_email": email},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table.id,
    )


def _contract(session: Session, project: Project, key: dict[str, Any]):
    contract = create_resolution_contract(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=_ENTITY_TYPE,
        strategy="deterministic_only",
        composite_key_config=_keys(key),
    )
    session.commit()
    return contract


def _seed_two_sources(session: Session, project: Project) -> tuple[Entity, Entity]:
    table_a = _table(session, project)
    table_b = _table(session, project)
    from_a = _customer(project, table=table_a, name="Ada Lovelace", email="ada@example.com")
    from_b = _customer(project, table=table_b, name="A. Lovelace", email="ada@example.com")
    session.add_all([from_a, from_b])
    session.commit()
    return from_a, from_b


def test_default_scope_key_links_the_same_customer_across_two_tables(
    db_session: Session, project: Project
) -> None:
    from_a, from_b = _seed_two_sources(db_session, project)
    contract = _contract(
        db_session,
        project,
        {"name": "email", "components": [{"kind": "property", "path": "contact_email"}]},
    )
    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["auto_merge"] == 1
    pair = {result.candidates[0].source_entity_id, result.candidates[0].candidate_entity_id}
    assert pair == {from_a.id, from_b.id}
    scope = result.run.metadata_json["candidate_summary"]["composite_key"]["scope"]
    # Every key crosses sources, so the source spread is not counted.
    assert "entity_sources" not in scope
    assert scope["cross_source_keys"] == ["email"]
    assert scope["per_source_keys"] == []
    assert scope["warnings"] == []
    assert run_to_read(result.run).warnings == []


def test_per_source_key_is_reported_when_it_cannot_cross_the_sources_present(
    db_session: Session, project: Project
) -> None:
    _seed_two_sources(db_session, project)
    contract = _contract(
        db_session,
        project,
        {
            "name": "email",
            "scope": "source_asset",
            "components": [{"kind": "property", "path": "contact_email"}],
        },
    )
    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["auto_merge"] == 0
    composite = result.run.metadata_json["candidate_summary"]["composite_key"]
    assert composite["composite_keys"]["email"]["scope"] == "source_asset"
    assert composite["composite_keys"]["email"]["matches_across_sources"] is False
    scope = composite["scope"]
    assert scope["entity_sources"] == 2
    assert scope["per_source_keys"] == ["email"]
    (warning,) = scope["warnings"]
    assert "entities in 2 sources" in warning
    assert "No composite key on this contract matches across sources" in warning
    assert "scope 'project'" in warning
    assert run_to_read(result.run).warnings == [warning]


# ---------------------------------------------------- materialization resync


def _customer_mapping(session: Session, project: Project, table: DataTable):
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="customer mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": _ENTITY_TYPE,
            "identity_columns": ["customer_number"],
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
        },
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def test_declared_cross_source_key_survives_a_mapping_resync(
    db_session: Session, project: Project
) -> None:
    table = _table(db_session, project)
    mapping = _customer_mapping(db_session, project, table)
    compiled = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session, mapping=mapping, tenant_id=project.tenant_id
    )
    db_session.commit()
    assert compiled is not None
    compiled_keys = list(compiled.composite_key_config["keys"])
    declared = {
        "name": "email",
        "components": [{"kind": "property", "path": "contact_email"}],
    }
    _contract(db_session, project, declared)
    # A re-materialization resyncs the contract from the mapping.
    mapping.mapping_config = {**mapping.mapping_config, "name_column": "customer_number"}
    db_session.add(mapping)
    db_session.commit()
    resynced = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session, mapping=mapping, tenant_id=project.tenant_id
    )
    db_session.commit()

    assert resynced is not None
    names = [key["name"] for key in resynced.composite_key_config["keys"]]
    assert names == ["email", *(key["name"] for key in compiled_keys)]
    (email,) = [key for key in resynced.composite_key_config["keys"] if key["name"] == "email"]
    assert email["scope"] == "project"
    assert "shadowed_declared_composite_keys" not in (resynced.metadata_json or {})


# ------------------------------------------------------------------ migration


def _migration():
    path = (
        Path(__file__).parents[3]
        / "migrations"
        / "versions"
        / "0787_composite_key_scope_truthful.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0787", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_relabels_unconfined_keys_and_keeps_every_match_unchanged() -> None:
    migration = _migration()
    table_id = str(uuid.uuid4())
    unconfined = {
        "name": "email_and_name",
        "role": "entity_unique",
        "scope": "source_asset",
        "components": [
            {"kind": "property", "path": ["email"]},
            {"kind": "property", "path": ["name"]},
        ],
        "source": {},
    }
    tabular = {
        "name": "mapped",
        "role": "entity_unique",
        "scope": "source_asset",
        "components": [{"kind": "property", "path": ["_tabular", "identity", "id"]}],
        "source": {"kind": "tabular_mapping", "datatable_id": table_id},
    }
    already = {
        "name": "row",
        "role": "entity_unique",
        "scope": "source_asset",
        "components": [{"kind": "source_asset_id"}, {"kind": "property", "path": ["id"]}],
        "source": {},
    }
    project_key = {**unconfined, "name": "cross", "scope": "project"}

    rewritten = migration.rewrite_composite_key_config(
        {"keys": [unconfined, tabular, already, project_key]}
    )

    relabelled, prefixed, untouched, still_project = rewritten["keys"]
    assert relabelled == {**unconfined, "scope": "project"}
    assert prefixed["components"][0] == {"kind": "source_asset_id"}
    assert prefixed["scope"] == "source_asset"
    assert untouched == already
    assert still_project == project_key
    # The rewritten config is already what the new normalizer stores.
    assert normalize_composite_key_config(rewritten) == rewritten
    assert migration.rewrite_composite_key_config({}) == {}
