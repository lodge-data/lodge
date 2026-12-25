"""Machine sources remain retractable without removing independent human seals."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.migrations.legacy_marking_models import AccessMarkingAuthority
from backend.models.assets.edges import AssetEdge
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.classification import clear_pending
from backend.modules.permissions.data_access.marking_lineage import authorize_marking_lineage_inputs
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, migration_config
from backend.tests.support.legacy_markings import legacy_assignment, legacy_entity, legacy_marking
from backend.tests.support.marking_operators import _as, settle_markings


@pytest.mark.parametrize("propagates", [False, True])
@at_access_revision("0703")
def test_robot_projection_retracts_only_its_source_and_never_captures_a_human_seal(
    owner_engine, access_fixture, propagates
):
    f = access_fixture
    with Session(owner_engine) as session:
        marking = legacy_marking(session, f, sealed_by_default=True, propagates=propagates)
        session.add(
            AccessMarkingAuthority(
                tenant_id=f.tenant,
                marking_id=marking.id,
                user_id=uuid.UUID(f.principal.principal_id),
                may_remove=True,
            )
        )
        parent = legacy_entity(session, f, "Human classified source")
        child = legacy_entity(session, f, "Derived record")
        root = legacy_assignment(session, f, marking, parent, sealed=True)
        edge = AssetEdge(
            tenant_id=f.tenant,
            upstream_kind="entity",
            upstream_id=parent.id,
            downstream_kind="entity",
            downstream_id=child.id,
            edge_type="derived_from",
        )
        session.add(edge)
        session.flush()
        robot = legacy_assignment(
            session,
            f,
            marking,
            child,
            sealed=True,
            origin="derived",
            parent_assignment_id=root.id,
            source_edge_id=edge.id,
        )
        ids = {
            "root": root.id,
            "robot": robot.id,
            "child": child.id,
            "edge": edge.id,
            "p": f.project,
        }
        session.commit()
    command.upgrade(migration_config(owner_engine), "0704")
    with _as(owner_engine, f) as session:
        if not propagates:
            assert (
                session.scalar(
                    text(
                        "SELECT verified_at FROM "
                        "lodge_private.marking_source_provenance WHERE "
                        "source_id=:robot"
                    ),
                    ids,
                )
                is not None
            )
            assert (
                session.scalar(
                    text("SELECT removed_at FROM lodge_private.steward_markings WHERE id=:robot"),
                    ids,
                )
                is not None
            )
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.sealed_requirements "
                        "WHERE target_id=:child"
                    ),
                    ids,
                )
                == 0
            )
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.access_record_holds "
                        "WHERE rule_id=:robot"
                    ),
                    ids,
                )
                == 0
            )
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM "
                        "lodge_private.marking_retirement_evidence WHERE "
                        "source_kind='robot_retraction' AND source_id=:robot"
                    ),
                    ids,
                )
                == 1
            )
            return
        assert session.scalar(
            text("SELECT lodge_private.robot_marking_source_current(:robot)"), ids
        )
        with pytest.raises(DBAPIError, match="current robot source"):
            with session.begin_nested():
                session.execute(text("SELECT lodge_private.retract_marking_source(:robot)"), ids)
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.sealed_requirements WHERE target_id=:child"
                ),
                ids,
            )
            == 0
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM access_requirement_contributions WHERE source_id=:robot"
                ),
                ids,
            )
            == 1
        )
        source = uuid.uuid4()
        session.execute(
            text(
                "SELECT lodge_set_access_contributions(:p,'lineage',:s,json"
                "b_build_array(jsonb_build_object('target_kind','entity','t"
                "arget_id',CAST(:child AS uuid),'tuple_id',(SELECT tuple_id "
                "FROM access_requirement_contributions WHERE "
                "source_id=:robot))))"
            ),
            {**ids, "s": source},
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.sealed_requirements WHERE target_id=:child"
                ),
                ids,
            )
            == 1
        )
        with pytest.raises(DBAPIError, match="Verified initiator"):
            with session.begin_nested():
                session.execute(text("DELETE FROM asset_edges WHERE id=:edge"), ids)
        authorize_marking_lineage_inputs(session)
        session.execute(text("DELETE FROM asset_edges WHERE id=:edge"), ids)
        assert not session.scalar(
            text("SELECT lodge_private.robot_marking_source_current(:robot)"), ids
        )
        session.commit()
        settle_markings(owner_engine)
        assert (
            session.scalar(text("SELECT lodge_private.reconcile_marking_sources(:p,200)"), ids) == 0
        )
        assert (
            session.scalar(
                text("SELECT removed_at FROM lodge_private.steward_markings WHERE id=:robot"), ids
            )
            is not None
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM access_requirement_contributions WHERE source_id=:robot"
                ),
                ids,
            )
            == 0
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.sealed_requirements "
                    "WHERE target_id=:child AND removed_at IS NULL"
                ),
                ids,
            )
            == 1
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_requirement_contributions WHERE source_id=:s"),
                {"s": source},
            )
            == 1
        )
        with pytest.raises(DBAPIError, match="robot-owned"):
            with session.begin_nested():
                session.execute(text("SELECT lodge_private.retract_marking_source(:root)"), ids)


@pytest.mark.parametrize("invalid", ["missing", "sealed_variant"])
@at_access_revision("0703")
def test_unproven_robot_is_held_and_classifier_cannot_clear_its_maintenance_source(
    owner_engine, access_fixture, invalid
):
    f = access_fixture
    with Session(owner_engine) as session:
        marking = legacy_marking(session, f, propagates=invalid != "missing")
        target = legacy_entity(session, f)
        evidence = {}
        if invalid == "sealed_variant":
            parent = legacy_entity(session, f, "Original plain decision")
            source = legacy_assignment(session, f, marking, parent, sealed=False)
            edge = AssetEdge(
                tenant_id=f.tenant,
                upstream_kind="entity",
                upstream_id=parent.id,
                downstream_kind="entity",
                downstream_id=target.id,
                edge_type="derived_from",
            )
            session.add(edge)
            session.flush()
            evidence = {"parent_assignment_id": source.id, "source_edge_id": edge.id}
        robot = legacy_assignment(
            session,
            f,
            marking,
            target,
            origin="derived" if invalid == "sealed_variant" else "reconciled",
            sealed=True,
            **evidence,
        )
        ids = {"robot": robot.id, "target": target.id, "p": f.project}
        session.commit()
    command.upgrade(migration_config(owner_engine), "0704")
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.access_record_holds "
                    "WHERE source_kind='maintenance' AND rule_id=:robot"
                ),
                ids,
            )
            == 1
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM access_requirement_contributions WHERE source_id=:robot"
                ),
                ids,
            )
            == 0
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.sealed_requirements "
                    "WHERE target_id=:target AND control_only"
                ),
                ids,
            )
            == 1
        )
        # Today's rule lifecycle also clears the ledger that revision 0890 adds.
        session.execute(
            text(
                "CREATE TABLE lodge_private.access_hold_sources(project_id uuid,"
                "target_kind text,instance_id uuid,rule_id uuid)"
            )
        )
        # The normal rule lifecycle owns only rule holds, even when no rule exists.
        clear_pending(session, f.project, AssetKind.ENTITY, [ids["target"]])
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.access_record_holds "
                    "WHERE source_kind='maintenance' AND rule_id=:robot"
                ),
                ids,
            )
            == 1
        )
        for statement in (
            "SELECT lodge_private.retract_marking_source(:robot)",
            "SELECT lodge_private.verify_marking_source_registration(:robot)",
        ):
            with pytest.raises(DBAPIError, match="unresolved"):
                with session.begin_nested():
                    session.execute(text(statement), ids)
        with pytest.raises(DBAPIError, match="still require"):
            with session.begin_nested():
                session.execute(text("SELECT lodge_private.assert_legacy_marking_sources_ready()"))
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.access_record_holds "
                    "WHERE source_kind='maintenance' AND rule_id=:robot"
                ),
                ids,
            )
            == 1
        )
