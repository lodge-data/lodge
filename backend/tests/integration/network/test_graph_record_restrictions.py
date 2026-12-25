"""The graph probe is true exactly while a graph record of the project is restricted.

``lodge_project_has_graph_restrictions`` decides whether packed graphs, stored
totals and public artifacts may be shared by every reader, so a false answer
for a restricted graph releases data to anonymous viewers. It must be true for
every way a graph record can be withheld, and false for a project whose only
access tuples govern files, documents, tables or pipelines, or records that
have since been opened. ``lodge_project_has_access_tuples`` (the project-wide
probe the response cache keeps) stays true in those cases: tuples are never
removed.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.gated_counts import project_has_record_access
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.contributions import set_source_contributions
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    owner_role,
    restrict_entity,
    restrict_operation,
    restrict_record,
)
from backend.tests.support.protected_values import protect_property

pytestmark = pytest.mark.integration


def _graph_restricted(session: Session, project: Project | uuid.UUID) -> bool:
    project_id = project if isinstance(project, uuid.UUID) else project.id
    query = text("SELECT lodge_project_has_graph_restrictions(:p)")
    return bool(session.scalar(query, {"p": project_id}))


def _ever_had_tuples(session: Session, project: Project | uuid.UUID) -> bool:
    project_id = project if isinstance(project, uuid.UUID) else project.id
    query = text("SELECT lodge_project_has_access_tuples(:p)")
    return bool(session.scalar(query, {"p": project_id}))


def _effective(session: Session, table: str, record_id: uuid.UUID) -> uuid.UUID | None:
    """A record's effective requirement, read past the row security that hides it."""

    with owner_role(session):
        return session.execute(
            text(f"SELECT access_tuple_id FROM public.{table} WHERE id = :id"), {"id": record_id}
        ).scalar_one()


def _graph(session: Session, project: Project) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Two open facilities and the open relationship between them, as ids."""

    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name="Huntsville Plant",
        properties={"tier": "gold"},
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name="Seattle Depot",
    )
    session.add_all([source, target])
    session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="supplies",
        properties={},
    )
    session.add(relationship)
    ids = source.id, target.id, relationship.id
    session.commit()
    return ids


def _contribute(
    session: Session,
    defined: AthleteKeys,
    source_kind: str,
    kind: AssetKind,
    target_id: uuid.UUID,
    source_id: uuid.UUID,
    *values: str,
) -> None:
    """Set (or, with no values, withdraw) one source's requirement on one record."""

    requirement = (
        AccessRequirements(
            frozenset(
                {ScopeRequirement(defined.dimension, frozenset(defined.keys[v] for v in values))}
            )
        )
        if values
        else None
    )
    with owner_role(session):
        set_source_contributions(
            session,
            defined.project_id,
            source_kind=source_kind,  # type: ignore[arg-type]
            source_id=source_id,
            contributions=[(kind, target_id, requirement)],
        )
    session.commit()


def _hold(session: Session, project: Project, entity_id: uuid.UUID) -> None:
    with owner_role(session):
        session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds(project_id, target_kind, target_id) "
                "VALUES (:p, 'entity', :id)"
            ),
            {"p": project.id, "id": entity_id},
        )
    session.commit()


def _classification_rule(session: Session, project: Project, *, applied: bool) -> None:
    """An enabled rule classifying entities; pending until its version is applied."""

    with owner_role(session):
        session.execute(
            text(
                "INSERT INTO access_rules"
                "(project_id, tenant_id, kind, name, definition, version, applied_version) "
                "VALUES (:p, :t, 'classification', 'Classify facilities', "
                '\'{"kind":"classification","selector":{"asset_kinds":["entity"]}}\'::jsonb, '
                "1, :applied)"
            ),
            {"p": project.id, "t": project.tenant_id, "applied": 1 if applied else 0},
        )
    session.commit()


def test_an_unrestricted_graph_is_shared_and_a_directly_restricted_entity_is_not(
    db_session: Session, project: Project
) -> None:
    source, _target, _relationship = _graph(db_session, project)
    assert _graph_restricted(db_session, project) is False
    assert project_has_record_access(db_session, project.id) is False

    restrict_entity(
        db_session, define_dimension(db_session, project, "team", ["staff"]), source, "staff"
    )
    db_session.commit()

    assert _graph_restricted(db_session, project) is True
    assert project_has_record_access(db_session, project.id) is True


@pytest.mark.parametrize("source_kind", ["lineage", "history", "direct", "folder", "rule"])
def test_an_entity_restricted_through_a_contribution_restricts_the_graph_until_it_is_withdrawn(
    db_session: Session, project: Project, source_kind: str
) -> None:
    source, _target, _relationship = _graph(db_session, project)
    defined = define_dimension(db_session, project, "team", ["staff"])
    contribution_source = uuid.uuid4()

    _contribute(
        db_session, defined, source_kind, AssetKind.ENTITY, source, contribution_source, "staff"
    )
    assert _effective(db_session, "entities", source) is not None
    assert _graph_restricted(db_session, project) is True

    # Opening the record withdraws the contribution; its tuple stays interned.
    _contribute(db_session, defined, source_kind, AssetKind.ENTITY, source, contribution_source)
    assert _effective(db_session, "entities", source) is None
    assert _graph_restricted(db_session, project) is False
    assert _ever_had_tuples(db_session, project) is True


def test_a_restricted_relationship_between_open_entities_restricts_the_graph(
    db_session: Session, project: Project
) -> None:
    source, target, relationship = _graph(db_session, project)
    restrict_record(
        db_session,
        define_dimension(db_session, project, "team", ["staff"]),
        "entity_relationships",
        relationship,
        "staff",
    )
    db_session.commit()
    assert _effective(db_session, "entities", source) is None
    assert _effective(db_session, "entities", target) is None
    assert _effective(db_session, "entity_relationships", relationship) is not None

    assert _graph_restricted(db_session, project) is True


def test_a_relationship_restricted_through_a_contribution_restricts_the_graph(
    db_session: Session, project: Project
) -> None:
    _source, _target, relationship = _graph(db_session, project)
    defined = define_dimension(db_session, project, "team", ["staff"])
    _contribute(
        db_session,
        defined,
        "relationship",
        AssetKind.RELATIONSHIP,
        relationship,
        uuid.uuid4(),
        "staff",
    )

    assert _graph_restricted(db_session, project) is True


def test_a_protected_graph_property_restricts_the_graph(
    db_session: Session, project: Project
) -> None:
    source, _target, _relationship = _graph(db_session, project)
    protect_property(
        db_session,
        define_dimension(db_session, project, "team", ["staff"]),
        source,
        "tier",
        "staff",
    )
    db_session.commit()
    # The record itself stays readable; only the property is withheld.
    assert _effective(db_session, "entities", source) is None

    assert _graph_restricted(db_session, project) is True


@pytest.mark.parametrize("property_name", [None, "tier"])
def test_an_embed_only_restriction_restricts_the_graph(
    db_session: Session, project: Project, property_name: str | None
) -> None:
    source, _target, _relationship = _graph(db_session, project)
    restrict_operation(
        db_session,
        define_dimension(db_session, project, "release", ["public"]),
        "entity",
        source,
        "embed",
        "public",
        property_name=property_name,
    )
    db_session.commit()
    assert _effective(db_session, "entities", source) is None

    assert _graph_restricted(db_session, project) is True


@pytest.mark.parametrize("applied", [False, True], ids=["pending", "applied"])
def test_an_enabled_classification_rule_restricts_the_graph(
    db_session: Session, project: Project, applied: bool
) -> None:
    _graph(db_session, project)
    _classification_rule(db_session, project, applied=applied)

    assert _graph_restricted(db_session, project) is True


def test_a_record_hold_restricts_the_graph(db_session: Session, project: Project) -> None:
    source, _target, _relationship = _graph(db_session, project)
    _hold(db_session, project, source)

    assert _graph_restricted(db_session, project) is True


def _document(session: Session, project: Project) -> uuid.UUID:
    document = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title="Private memo",
        source_path="memo.txt",
    )
    session.add(document)
    session.flush()
    return document.id


def _file(session: Session, project: Project) -> uuid.UUID:
    asset = FileAsset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="My file",
        filename="mine.txt",
        blob_key=f"my-files/{uuid.uuid4()}",
        size_bytes=4,
    )
    session.add(asset)
    session.flush()
    return asset.id


def _table(session: Session, project: Project) -> uuid.UUID:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Payroll",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "salary", "type": "number"}],
        row_count=0,
        source_filename="payroll.csv",
    )
    session.add(table)
    session.flush()
    return table.id


def _pipeline(session: Session, project: Project) -> uuid.UUID:
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Nightly receipts",
        workspace_kind="workflow_automation",
        owner_id=project.owner_id,
        created_by=project.owner_id,
        updated_by=project.owner_id,
    )
    session.add(definition)
    session.flush()
    return definition.id


_NON_GRAPH_ASSETS: dict[str, Callable[[Session, Project], uuid.UUID]] = {
    "documents": _document,
    "files": _file,
    "data_tables": _table,
    "managed_pipeline_definitions": _pipeline,
}


def test_tuples_on_files_documents_tables_and_pipelines_do_not_restrict_the_graph(
    db_session: Session, project: Project
) -> None:
    _graph(db_session, project)
    defined = define_dimension(db_session, project, "team", ["staff"])
    for table, create in _NON_GRAPH_ASSETS.items():
        restrict_record(db_session, defined, table, create(db_session, project), "staff")
    db_session.commit()

    assert _ever_had_tuples(db_session, project) is True
    assert _graph_restricted(db_session, project) is False
    assert project_has_record_access(db_session, project.id) is False


def test_a_reopened_record_no_longer_restricts_the_graph(
    db_session: Session, project: Project
) -> None:
    source, _target, relationship = _graph(db_session, project)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, source, "staff")
    restrict_record(db_session, defined, "entity_relationships", relationship, "staff")
    db_session.commit()
    assert _graph_restricted(db_session, project) is True

    with owner_role(db_session):
        for table, record in (("entities", source), ("entity_relationships", relationship)):
            db_session.execute(
                text(f"UPDATE {table} SET own_access_tuple_id = NULL WHERE id = :id"),
                {"id": record},
            )
    db_session.commit()

    assert _ever_had_tuples(db_session, project) is True
    assert _graph_restricted(db_session, project) is False


def test_a_project_the_caller_cannot_place_answers_restricted(
    db_session: Session, project: Project
) -> None:
    """False releases the shared graph, so the probe fails closed."""
    _graph(db_session, project)
    project_id, tenant_id = project.id, project.tenant_id
    db_session.commit()

    with tenant_scope(tenant_id):
        assert _graph_restricted(db_session, project_id) is False
    with tenant_scope(uuid.uuid4()):
        assert _graph_restricted(db_session, project_id) is True
    assert (
        db_session.execute(
            text("SELECT lodge_project_has_graph_restrictions(:p)"), {"p": uuid.uuid4()}
        ).scalar_one()
        is True
    )


def test_the_probe_is_a_definer_function_the_runtime_role_may_only_execute(
    db_session: Session,
) -> None:
    row = db_session.execute(
        text(
            "SELECT p.prosecdef, p.proconfig, "
            "has_function_privilege('lodge_app', p.oid, 'EXECUTE') AS runtime, "
            "has_function_privilege('public', p.oid, 'EXECUTE') AS anyone "
            "FROM pg_proc p WHERE p.oid = "
            "'public.lodge_project_has_graph_restrictions(uuid)'::regprocedure"
        )
    ).one()
    assert row.prosecdef is True
    assert "search_path=pg_catalog, public, pg_temp" in row.proconfig
    assert row.runtime is True
    assert row.anyone is False


# Graph rows whose requirement the record-access trigger derives from a parent.
# The probe reads the parents, so a derived row can be restricted only through one
# of these, or through a container a graph read never returns.
_PROBED_PARENTS = {"entities", "entity_relationships", "network_graph_projections"}
# Workspace pins inherit their workspace's requirement; they are read only
# through that workspace, never by a project graph read.
_NON_GRAPH_CONTAINERS = {"network_workspaces"}


def _record_access_parents(session: Session) -> dict[str, set[str]]:
    rows = session.execute(
        text(
            "SELECT tgrelid::regclass::text AS relation, encode(tgargs, 'escape') AS args "
            "FROM pg_trigger WHERE tgname = 'lodge_record_access' AND NOT tgisinternal"
        )
    ).all()
    parents: dict[str, set[str]] = {}
    for row in rows:
        args = [arg for arg in row.args.split("\\000") if arg]
        parents[row.relation.removeprefix("public.")] = set(args[0::2])
    return parents


def test_every_graph_row_derives_its_requirement_from_a_probed_parent(
    db_session: Session,
) -> None:
    parents = _record_access_parents(db_session)
    derived = {
        table for table, named in parents.items() if named & {"entities", "entity_relationships"}
    }
    assert derived, "no table inherits from a graph record; the trigger catalogue changed"
    for table in derived:
        unprobed = parents[table] - _PROBED_PARENTS - _NON_GRAPH_CONTAINERS
        assert not unprobed, (table, unprobed)
    assert parents["entities"] == set()
    assert parents["entity_relationships"] == {"entities"}

    # Governance writes an own requirement only onto an asset table it names. No
    # derived graph row may become one, or it could be restricted while its
    # parents read open.
    with owner_role(db_session):
        definition = db_session.execute(
            text(
                "SELECT pg_get_functiondef('lodge_private.access_asset_table(text)'::regprocedure)"
            )
        ).scalar_one()
    governed = set(re.findall(r"THEN '([a-z_]+)'", definition))
    assert _PROBED_PARENTS <= governed
    leaked = (derived - _PROBED_PARENTS) & governed
    assert not leaked, sorted(leaked)


@pytest.mark.parametrize(
    ("table", "index"),
    [
        ("entities", "ix_entities_restricted_project"),
        ("entity_relationships", "ix_entity_relationships_restricted_project"),
    ],
)
def test_the_record_probes_are_bounded_by_the_project(
    db_session: Session, project: Project, table: str, index: str
) -> None:
    db_session.execute(text("SET LOCAL enable_seqscan = off"))
    # On an empty table PostgreSQL can tie-break in favor of a wider project
    # index. Verify the partial index itself and the actual project bound.
    definition = db_session.execute(
        text(
            "SELECT pg_get_indexdef(indexrelid) FROM pg_index WHERE indisvalid "
            "AND indexrelid=to_regclass(:idx) AND indrelid=to_regclass(:tbl)"
        ),
        {"idx": f"public.{index}", "tbl": f"public.{table}"},
    ).scalar_one()
    assert definition.endswith("USING btree (project_id) WHERE (access_tuple_id IS NOT NULL)")
    query = text(
        f"EXPLAIN SELECT EXISTS (SELECT 1 FROM public.{table} r "
        "WHERE r.project_id = :p AND r.access_tuple_id IS NOT NULL)"
    )
    plan = "\n".join(db_session.execute(query, {"p": project.id}).scalars())
    assert f"Index Cond: (project_id = '{project.id}'::uuid)" in plan, plan
