"""Actual edge removal must authorize every derived destination it withdraws."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.migrations.legacy_marking_models import AccessMarkingAuthority
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.edges import delete_edge, update_edge
from backend.modules.permissions.data_access import marking_operator as operator
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    migration_config,
)
from backend.tests.support.legacy_markings import legacy_assignment, legacy_entity, legacy_marking
from backend.tests.support.marking_operators import _as, settle_markings


@pytest.mark.parametrize(
    "action,operation",
    [
        ("delete", "agent"),
        ("update", "agent"),
        ("assignment", "agent"),
        ("delete", None),
        ("assignment", None),
    ],
)
@pytest.mark.parametrize("independent", ["none", "plain", "sealed"])
@at_access_revision("0703")
def test_actual_source_change_requires_descendant_project_authority_and_preserves_other_sources(
    engine, owner_engine, access_fixture, independent, action, operation
):
    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        marking = legacy_marking(
            session,
            f,
            blocks_read=False,
            blocks_export=False,
            blocks_embed=False,
            blocks_agent=operation == "agent",
            blocks_aggregate=False,
        )
        destination = Project(tenant_id=f.tenant, name="Independent destination", owner_id=actor)
        root = legacy_entity(session, f, "Source decision")
        middle = legacy_entity(session, f, "Direct derived record")
        replacement = legacy_entity(session, f, "Replacement source")
        session.add(destination)
        session.flush()
        leaf = Entity(
            tenant_id=f.tenant,
            project_id=destination.id,
            entity_type="record",
            canonical_name="Further derived record",
        )
        insert_at_revision(session, leaf)
        source = legacy_assignment(session, f, marking, root)
        own = (
            legacy_assignment(session, f, marking, leaf, sealed=independent == "sealed")
            if independent != "none"
            else None
        )
        session.add(
            AccessMarkingAuthority(
                tenant_id=f.tenant,
                marking_id=marking.id,
                user_id=actor,
                may_assign=False,
                may_grant=False,
                may_remove=True,
            )
        )
        edges = [
            AssetEdge(
                tenant_id=f.tenant,
                upstream_kind="entity",
                upstream_id=a,
                downstream_kind="entity",
                downstream_id=b,
                edge_type="derived_from",
            )
            for a, b in ((root.id, middle.id), (middle.id, leaf.id))
        ]
        session.add_all(edges)
        session.flush()
        values = {
            "mark": marking.id,
            "replacement": replacement.id,
            "root": root.id,
            "destination": destination.id,
            "leaf": leaf.id,
            "middle": middle.id,
            "edge": edges[0].id,
            "source": source.id,
            "own": own.id if own else None,
        }
        session.commit()
    command.upgrade(migration_config(owner_engine), "0704")
    settle_markings(owner_engine)
    with Session(owner_engine) as session:
        keys = session.execute(
            text(
                "SELECT plain_key,sealed_key FROM lodge_private.legacy_marking_keys "
                "WHERE project_id=:destination AND marking_id=:mark"
            ),
            values,
        ).one()
        values["root_key"] = session.scalar(
            text(
                "SELECT plain_key FROM lodge_private.legacy_marking_keys "
                "WHERE project_id=:project AND marking_id=:mark"
            ),
            {"project": f.project, "mark": values["mark"]},
        )
        session.execute(
            text(
                "DELETE FROM access_key_authorities WHERE project_id=:destination "
                "AND key_id=:key AND holder_kind='user' AND holder_id=:actor"
            ),
            {**values, "key": keys.plain_key, "actor": actor},
        )
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        with pytest.raises(DBAPIError, match="Current marking removal authority"):
            edge = session.get(AssetEdge, values["edge"])
            assert edge is not None
            if action == "assignment":
                operator.remove_marking_assignment(
                    session, f.project, values["source"], actor, key_id=values["root_key"]
                )
            elif action == "delete":
                delete_edge(session, edge)
            else:
                update_edge(
                    session, edge, upstream_kind=AssetKind.ENTITY, upstream_id=values["replacement"]
                )
        session.rollback()
    with Session(owner_engine) as session:
        saved_edge = session.get(AssetEdge, values["edge"])
        assert saved_edge is not None and saved_edge.upstream_id == values["root"]
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.steward_markings a "
                    "JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id "
                    "WHERE p.root_source_id=:source AND a.removed_at IS NULL"
                ),
                values,
            )
            == 3
        )
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_remove) SELECT tenant_id,project_id,dimension_id,id,"
                "'user',:actor,true FROM access_keys WHERE id=:key"
            ),
            {"actor": actor, "key": keys.plain_key},
        )
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        edge = session.get(AssetEdge, values["edge"])
        assert edge is not None
        if action == "assignment":
            operator.remove_marking_assignment(
                session, f.project, values["source"], actor, key_id=values["root_key"]
            )
        elif action == "delete":
            delete_edge(session, edge)
        else:
            update_edge(
                session, edge, upstream_kind=AssetKind.ENTITY, upstream_id=values["replacement"]
            )
        session.commit()
        settle_markings(owner_engine)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.steward_markings a "
                    "JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id "
                    "WHERE p.root_source_id=:source AND a.target_id IN(:middle,:leaf) "
                    "AND a.removed_at IS NULL"
                ),
                values,
            )
            == 0
        )
        if values["own"]:
            assert session.scalar(
                text("SELECT removed_at IS NULL FROM lodge_private.steward_markings WHERE id=:own"),
                values,
            )
        if independent == "sealed":
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.sealed_requirements "
                        "WHERE project_id=:destination AND target_id=:leaf "
                        "AND key_id=:key AND removed_at IS NULL"
                    ),
                    {**values, "key": keys.sealed_key},
                )
                == 1
            )
    with _as(engine, f) as session:
        denied = set(
            session.scalars(
                text(
                    "SELECT target_id FROM lodge_denied_access_operations("
                    ":destination,'entity',ARRAY[CAST(:leaf AS uuid)],'agent')"
                ),
                values,
            )
        )
        assert denied == ({values["leaf"]} if independent != "none" and operation else set())
