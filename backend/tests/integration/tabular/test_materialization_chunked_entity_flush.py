"""Existing entities a materialization changes are written in chunks, not per row.

A directory table attaches facts to staff records another mapping owns
through a unique email identifier, the shape of a resolving mapping that
updates thousands of existing records. Every changed record must be written
by chunked statements so the ``entities`` statement triggers fire once per
chunk, a cancel requested mid-write must stop within one chunk, and the
per-row access trigger must not read the project's whole branch ledger.
"""

# ruff: noqa: F403,F405

from __future__ import annotations

import json
import math

from sqlalchemy import text

from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.modules.ontology.projection.materialization_progress import MaterializationCancelled
from backend.modules.ontology.tabular_mapping.materialization import entity_flush
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403
from backend.tests.support.statements import Statements

_RECORDS = 30
_CHUNK = 8


def _claim(namespace: str) -> dict[str, Any]:
    return {
        "identifier_claims": [
            {"namespace": namespace, "column": "email", "role": "entity_unique", "confidence": 1}
        ]
    }


def _staff_rows() -> list[dict[str, Any]]:
    return [
        {"email": f"s{index}@example.com", "name": f"Staff {index}", "title": "Coach"}
        for index in range(_RECORDS)
    ]


def _directory_rows() -> list[dict[str, Any]]:
    return [
        {"email": f"s{index}@example.com", "full_name": f"Dir {index}", "given_name": f"G{index}"}
        for index in range(_RECORDS)
    ]


def _owner_and_directory(
    session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> tuple[DataTable, TabularOntologyMapping]:
    _seed_ontology(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["staff_member"]
    )
    namespace = IdentityNamespace(tenant_id=project.tenant_id, name="staff_email", display_name="E")
    session.add(namespace)
    session.commit()
    staff_table = _datatable(
        session, project, name="Staff", columns=_columns("email", "name", "title")
    )
    staff = _mapping(
        session,
        staff_table,
        entity_type="staff_member",
        identity_columns=["email"],
        name_column="name",
        property_mappings=[
            {"column": "email", "property": "email", "type": "string"},
            {"column": "title", "property": "title", "type": "string"},
        ],
    )
    staff.mapping_config = {**staff.mapping_config, "identity_resolution": _claim("staff_email")}
    directory_table = _datatable(
        session, project, name="Directory", columns=_columns("email", "full_name", "given_name")
    )
    directory = _mapping(
        session,
        directory_table,
        entity_type="staff_member",
        identity_columns=["email"],
        name_column="full_name",
        property_mappings=[{"column": "given_name", "property": "given_name", "type": "string"}],
    )
    directory.mapping_config = {
        **directory.mapping_config,
        "identity_resolution": _claim("staff_email"),
    }
    session.add_all([staff, directory])
    session.commit()
    _patch_rows(monkeypatch, {staff_table.id: _staff_rows(), directory_table.id: _directory_rows()})
    _materialize(session, project, staff, staff_table)
    return directory_table, directory


def _materialize(
    session: Session, project: Project, mapping: TabularOntologyMapping, table: DataTable
) -> TabularOntologyMaterializationRun:
    return materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


def test_attached_rows_update_existing_records_once_per_chunk(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory_table, directory = _owner_and_directory(db_session, project, monkeypatch)
    monkeypatch.setattr(entity_flush, "_CHUNK_SIZE", _CHUNK)
    with Statements(db_session.connection().engine) as statements:
        run = _materialize(db_session, project, directory, directory_table)
    assert run.status == "completed", run.failures

    updates = [s for s in statements.seen if s.lstrip().upper().startswith("UPDATE ENTITIES")]
    per_row = [s for s in updates if "WHERE entities.id = %(" in s]
    chunked = [s for s in updates if s.startswith("UPDATE entities AS entity SET")]
    assert per_row == []
    assert len(chunked) == math.ceil(_RECORDS / _CHUNK)
    db_session.expire_all()
    staff = [entity for entity in _entities(db_session, project) if entity.archived_at is None]
    assert len(staff) == _RECORDS
    for entity in staff:
        index = entity.canonical_name.removeprefix("Staff ")
        # The attached fact lands; the owner's name and facts stay the owner's.
        assert (entity.properties or {})["given_name"] == f"G{index}"
        assert (entity.properties or {})["title"] == "Coach"


def test_a_cancel_requested_mid_write_stops_within_one_chunk(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory_table, directory = _owner_and_directory(db_session, project, monkeypatch)
    monkeypatch.setattr(entity_flush, "_CHUNK_SIZE", _CHUNK)
    real_write = entity_flush._write_chunk
    written: list[int] = []

    def write_then_cancel(session, chunk, column_types) -> None:
        real_write(session, chunk, column_types)
        written.append(len(chunk))
        session.execute(
            text(
                "UPDATE tabular_ontology_materialization_runs SET cancel_requested_at=now() "
                "WHERE mapping_id=:m AND status='running'"
            ),
            {"m": directory.id},
        )

    monkeypatch.setattr(entity_flush, "_write_chunk", write_then_cancel)

    with pytest.raises(MaterializationCancelled):
        _materialize(db_session, project, directory, directory_table)

    assert written == [_CHUNK]


def _write_buffers(session: Session, entity_id: uuid.UUID) -> int:
    """Buffers one property write touches, BEFORE row triggers included."""

    properties_type = entity_flush._deployed_column_types(session)["properties"]
    plan = session.execute(
        text(
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) UPDATE entities SET properties = "
            f"CAST(CAST(properties AS jsonb) || '{{\"probe\": 1}}' AS {properties_type}) "
            "WHERE id = :id"
        ),
        {"id": entity_id},
    ).scalar_one()
    node = (plan if isinstance(plan, list) else json.loads(plan))[0]["Plan"]
    return int(node["Shared Hit Blocks"]) + int(node["Shared Read Blocks"])


def test_a_property_write_does_not_read_the_project_branch_ledger(
    db_session: Session, project: Project
) -> None:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="staff_member",
        canonical_name="Probe",
        properties={"probe": 0},
    )
    db_session.add(entity)
    db_session.commit()
    branch_id = uuid.uuid4()
    db_session.execute(
        text(
            "INSERT INTO project_branches (id, tenant_id, project_id, name, status, created_at, "
            "updated_at) VALUES (:b, :t, :p, 'ledger', 'merged', now(), now())"
        ),
        {"b": branch_id, "t": project.tenant_id, "p": project.id},
    )
    # A long materialization runs the trigger far past PL/pgSQL's five custom
    # plans, so measure the cached generic plan it settles on.
    db_session.execute(text("SET LOCAL plan_cache_mode = force_generic_plan"))
    _write_buffers(db_session, entity.id)  # warm the plan caches
    small = _write_buffers(db_session, entity.id)
    # Copy links of other records (recorded as deleted so no copy endpoints
    # are needed). The probe entity is in none of them, so its family walk
    # has nothing to follow; a project-wide walk read every one per write.
    db_session.execute(
        text(
            "INSERT INTO project_branch_changes (id, tenant_id, project_id, branch_id, "
            "resource_kind, resource_id, logical_resource_id, display_name, change_type, "
            "details, staged, created_at, updated_at) "
            "SELECT gen_random_uuid(), :t, :p, :b, 'entity', gen_random_uuid(), "
            "gen_random_uuid(), 'x', 'deleted', '{}', false, now(), now() "
            "FROM generate_series(1, 20000)"
        ),
        {"t": project.tenant_id, "p": project.id, "b": branch_id},
    )
    # A deployed ledger has statistics; without them every index looks empty.
    db_session.execute(text("ANALYZE project_branch_changes"))
    large = _write_buffers(db_session, entity.id)

    assert large - small < 25, (small, large)


def test_attached_rows_link_records_another_table_already_created(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The matched record is not new to the run, and this mapping never wrote
    it, so its relationship keys must be read for the window all the same."""

    teams_table = _datatable(db_session, project, name="Teams", columns=_columns("team"))
    teams = _mapping(
        db_session,
        teams_table,
        entity_type="team",
        identity_columns=["team"],
        name_column="team",
        property_mappings=[{"column": "team", "property": "team", "type": "string"}],
    )
    directory_table, directory = _owner_and_directory(db_session, project, monkeypatch)
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["team"],
        relationship_types=[("on_team", "staff_member", "team")],
    )
    directory.mapping_config = {
        **directory.mapping_config,
        "relationship_mappings": [
            {
                "relationship_type": "on_team",
                "target_entity_type": "team",
                "target_mapping_id": str(teams.id),
                "source_columns": ["given_name"],
                "target_identity_columns": ["team"],
            }
        ],
    }
    db_session.add_all([teams, directory])
    db_session.commit()
    rows = [{**row, "given_name": f"T{index % 3}"} for index, row in enumerate(_directory_rows())]
    _patch_rows(
        monkeypatch,
        {teams_table.id: [{"team": f"T{i}"} for i in range(3)], directory_table.id: rows},
    )
    _materialize(db_session, project, teams, teams_table)

    for _ in range(2):
        run = _materialize(db_session, project, directory, directory_table)
        assert (run.status, run.error) == ("completed", None)
        edges = db_session.exec(
            select(EntityRelationship).where(EntityRelationship.project_id == project.id)
        ).all()
        assert len(edges) == _RECORDS
