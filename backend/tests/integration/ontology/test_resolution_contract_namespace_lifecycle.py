"""Configured identity namespaces stay executable across contract versions."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
    IdentityNamespace,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.claims.claims import (
    backfill_identifier_claims_for_project,
)
from backend.modules.ontology.identity_resolution.claims.configured_properties import (
    require_registered_configured_namespaces,
)
from backend.modules.ontology.identity_resolution.contract_admin import (
    create_resolution_contract,
    supersede_contract,
)
from backend.modules.ontology.identity_resolution.name_rules import apply_name_rules
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_PROJECT_BRANCH_ID = None
_RUNS_PATH = "/api/admin/entity-resolution-runs"
_CONTRACTS_PATH = "/api/admin/entity-resolution-contracts"


def _game_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="game",
            display_name="Game",
            properties=[
                {"name": "court_metrics_game_id", "type": "string"},
                {"name": "gameid", "type": "string"},
            ],
        )
    )
    session.commit()


def _mapping_entity(session: Session, project: Project) -> Entity:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Games",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "gameid", "type": "TEXT"}],
        storage_format="postgres",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=13,
        status="active",
        name="Games v13",
        schema_fingerprint=uuid.uuid4().hex,
        mapping_config={
            "entity_type": "game",
            "identity_columns": ["gameid"],
            "property_mappings": [
                {"column": "gameid", "property": "gameid", "type": "string"},
                {
                    "column": "gameid",
                    "property": "court_metrics_game_id",
                    "type": "string",
                },
            ],
        },
    )
    session.add_all([table, mapping])
    session.commit()
    projection = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        projector_id=f"test-{mapping.id}",
        write_scope=f"test-{mapping.id}",
        status="completed",
        completed_at=datetime.now(timezone.utc) + timedelta(hours=1),
        metadata_json={
            "mapping_id": str(mapping.id),
            "schema_fingerprint": mapping.schema_fingerprint,
        },
    )
    session.add(projection)
    session.commit()
    materialized_at = datetime.now(timezone.utc)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="game",
        canonical_name="Game 42",
        properties={
            "gameid": " GAME-42 ",
            "_tabular": {
                "identity": {"gameid": " GAME-42 "},
                "mapping_id": str(mapping.id),
            },
        },
        source_asset_kind="datatable",
        source_asset_id=table.id,
        source_mapping_id=mapping.id,
        source_identity_key="game-42",
        projection_run_id=projection.id,
        mention_count=1,
        source_documents=[],
        created_at=materialized_at,
        updated_at=materialized_at,
    )
    session.add(entity)
    session.commit()
    return entity


def test_patch_registers_v4_namespace_before_queued_generic_backfill(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reproduce the production v3 -> v4 ``gameid`` transition end to end."""

    _game_type(db_session, project)
    entity = _mapping_entity(db_session, project)
    first = create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="game",
        strategy="deterministic_only",
        hard_identifier_namespaces=["court_metrics_game_id"],
    )
    second = supersede_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="game",
        current=first,
        qa_sample_size=99,
    )
    third = supersede_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="game",
        current=second,
        qa_sample_size=100,
    )
    completed = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=third.id,
        contract_version=third.version,
        entity_type_name="game",
        status=RESOLUTION_RUN_COMPLETED,
        engine="sql_deterministic",
        started_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
    )
    db_session.add(completed)
    db_session.commit()

    patched = admin_client.patch(
        f"{_CONTRACTS_PATH}/{third.id}",
        json={"hard_identifier_namespaces": ["gameid"]},
    )

    assert patched.status_code == 200, patched.text
    assert patched.json()["version"] == 4
    namespace = db_session.exec(
        select(IdentityNamespace).where(
            col(IdentityNamespace.tenant_id) == project.tenant_id,
            col(IdentityNamespace.name) == "gameid",
        )
    ).one()
    assert namespace.metadata_json == {
        "source": "resolution_contract",
        "entity_type": "game",
        "property": "gameid",
    }

    enqueued: list[uuid.UUID] = []
    import backend.api.admin_entity.resolution_runs as run_routes

    monkeypatch.setattr(
        run_routes,
        "enqueue_entity_resolution_run",
        lambda *, run_id: enqueued.append(run_id),
    )
    created = admin_client.post(
        _RUNS_PATH,
        json={
            "project_id": str(project.id),
            "contract_id": patched.json()["id"],
            "run_to_convergence": False,
        },
    )
    assert created.status_code == 201, created.text
    run_id = uuid.UUID(created.json()["id"])
    assert enqueued == [run_id]

    result = execute_queued_resolution_run(
        db_session,
        run_id=run_id,
        progress_session_factory=session_factory,
    )

    assert result is not None
    assert result.run.status == RESOLUTION_RUN_COMPLETED
    claim = db_session.exec(
        select(EntityIdentifierClaim).where(
            col(EntityIdentifierClaim.entity_id) == entity.id,
            col(EntityIdentifierClaim.namespace_name) == "gameid",
            col(EntityIdentifierClaim.revoked_at).is_(None),
        )
    ).one()
    assert claim.normalized_value == "game-42"
    assert claim.projection_run_id == entity.projection_run_id
    assert claim.source_asset_kind == "datatable"
    assert claim.source_asset_id == entity.source_asset_id
    assert claim.metadata_json == {
        "source": "entity.properties.contract_identity",
        "source_path": "_tabular.identity.gameid",
    }


def test_supersede_namespace_and_contract_roll_back_together(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _game_type(db_session, project)
    current = create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="game",
        strategy="deterministic_only",
        hard_identifier_namespaces=["court_metrics_game_id"],
    )
    db_session.commit()

    import backend.modules.ontology.identity_resolution.contract_admin as admin

    monkeypatch.setattr(
        admin,
        "disable_active_contracts",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("supersede failed")),
    )
    with pytest.raises(RuntimeError, match="supersede failed"):
        supersede_contract(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="game",
            current=current,
            hard_identifier_namespaces=["gameid"],
        )
    db_session.rollback()

    assert (
        db_session.exec(
            select(IdentityNamespace).where(
                col(IdentityNamespace.tenant_id) == project.tenant_id,
                col(IdentityNamespace.name) == "gameid",
            )
        ).one_or_none()
        is None
    )
    active = db_session.exec(
        select(EntityResolutionContract).where(
            col(EntityResolutionContract.id) == current.id,
            col(EntityResolutionContract.enabled).is_(True),
        )
    ).one()
    assert active.version == 1


def test_unsupported_namespace_leaves_predecessor_enabled_without_successor(
    db_session: Session,
    project: Project,
) -> None:
    _game_type(db_session, project)
    current = create_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="game",
        strategy="deterministic_only",
        hard_identifier_namespaces=["court_metrics_game_id"],
    )
    db_session.commit()

    with pytest.raises(InvalidResolutionContractError, match="not_a_game_property"):
        supersede_contract(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="game",
            current=current,
            hard_identifier_namespaces=["not_a_game_property"],
        )
    db_session.rollback()

    versions = db_session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.entity_type_name) == "game")
        .order_by(col(EntityResolutionContract.version))
    ).all()
    assert [(row.version, row.enabled) for row in versions] == [(1, True)]


def test_name_rule_supersede_inherits_namespace_registration_invariant(
    db_session: Session,
    project: Project,
) -> None:
    """A non-PATCH caller repairs a property-backed predecessor atomically."""

    _game_type(db_session, project)
    corrupt = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="game",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["gameid"],
    )
    db_session.add(corrupt)
    db_session.commit()

    successor, rules = apply_name_rules(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="game",
        changes=[{"name": "Final", "decision": "same_entity"}],
    )
    db_session.commit()

    assert successor.version == 2
    assert [rule["normalized_name"] for rule in rules] == ["final"]
    namespace = db_session.exec(
        select(IdentityNamespace).where(
            col(IdentityNamespace.tenant_id) == project.tenant_id,
            col(IdentityNamespace.name) == "gameid",
        )
    ).one()
    assert namespace.metadata_json["property"] == "gameid"


def test_supersede_registers_namespace_in_exact_branch_and_tenant_scope(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"gameid-{uuid.uuid4()}",
    )
    other_tenant_id = uuid.uuid4()
    db_session.add_all(
        [
            branch,
            IdentityNamespace(
                tenant_id=other_tenant_id,
                name="branch_gameid",
                display_name="Other tenant game ID",
            ),
        ]
    )
    db_session.commit()
    with selected_branch_scope(branch.id):
        db_session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="game",
                display_name="Game",
                properties=[{"name": "branch_gameid", "type": "string"}],
            )
        )
        db_session.commit()
        contract = supersede_contract(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="game",
            current=None,
            strategy="deterministic_only",
            hard_identifier_namespaces=["branch_gameid"],
        )
        db_session.commit()
        contract_branch_id = contract.project_branch_id

    assert contract_branch_id == branch.id
    namespaces = db_session.exec(
        select(IdentityNamespace)
        .where(col(IdentityNamespace.name) == "branch_gameid")
        .execution_options(include_all_project_branches=True)
    ).all()
    assert {row.tenant_id for row in namespaces} == {other_tenant_id, project.tenant_id}


def test_corrupt_missing_namespace_fails_before_legacy_entity_scan(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="game",
            version=1,
            enabled=True,
            strategy="deterministic_only",
            hard_identifier_namespaces=["gameid"],
        )
    )
    db_session.commit()

    with pytest.raises(
        InvalidResolutionContractError,
        match=r"configured identity namespace\(s\) are not registered: \['gameid'\]",
    ):
        backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="game",
        )


def test_missing_namespace_helper_raises_operator_readable_contract_error() -> None:
    with pytest.raises(
        InvalidResolutionContractError,
        match=r"configured identity namespace\(s\) are not registered: \['gameid'\]",
    ):
        require_registered_configured_namespaces(
            frozenset({"gameid"}), registered_namespaces={"doi"}
        )
