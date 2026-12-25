"""The rebuild comparator proves rebuild == live on projects built by the real writers.

Each project is built with the writers a deployment runs: source ingestion and
a merge of two mentions, a manual create, a profile edit, an action write, a
revision merge that folds a member's edit onto its survivor, and a split.
After every step the comparator must report that the entity layer equals its
rebuild, and it must name the field when live state is changed behind the
ledger's back.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import InternalError, OperationalError, ProgrammingError
from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.entity_profiles.service import update_entity_profile_overrides
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.rebuild_compare.report import Report
from backend.modules.ontology.rebuild_compare.scan import begin_read_only, rebuild_compare
from backend.modules.ontology.source_entities.contributions import (
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)
from backend.modules.tenants.service import create_tenant
from backend.scripts.ontology.ontology_rebuild_compare import operator_scope
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.database_roles import owner_role, system_scope
from backend.tests.support.survivor_scenarios import (
    Member,
    build_scenario,
    merge_all,
    split_off,
)

pytestmark = pytest.mark.integration


def _compare(session: Session, project: Project, *, batch_size: int = 2) -> Report:
    session.flush()
    with owner_role(session):
        return rebuild_compare(session.connection(), project.id, batch_size=batch_size)


def _fields(report: Report) -> set[str]:
    return {mismatch.field for mismatch in report.mismatches}


def _mention(
    session: Session,
    project: Project,
    source_id: uuid.UUID,
    *,
    key: str,
    name: str,
    properties: dict,
    merge_into: Entity | None = None,
    reader: tuple[Project, User] | None = None,
) -> Entity:
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="tabular_projector:test",
        write_scope="tabular_projector:test",
    )
    contribution = upsert_source_entity_contribution(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key=key,
        extractor_id="document_entity_projector",
        entity_type="organization",
        entity_name=name,
        entity_properties=properties,
        evidence_text=f"{name} row",
        evidence_locator=None,
        projection_envelope=envelope,
    )
    with _as(*reader) if reader else system_scope(session):
        outcome = project_source_entity_contribution(
            session,
            contribution=contribution,
            merge_with_entity_id=merge_into.id if merge_into else None,
            projection_envelope=envelope,
        )
    return outcome.entity


def _manual_entity(session: Session, project: Project, name: str, properties: dict) -> Entity:
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="manual_entity_create",
        projector_id="graph_fact_manual",
        write_scope=f"graph_fact_manual:{uuid.uuid4()}",
    )
    return create_entity(
        session,
        project.id,
        "organization",
        name,
        properties=properties,
        context="added by hand",
        projection_envelope=envelope,
        actor_id=None,
    )


def test_each_writer_leaves_a_project_that_rebuilds_to_live(
    db_session: Session, project: Project, member: User
) -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    acme = _mention(
        db_session, project, first, key="a", name="Acme Corp", properties={"city": "Madison"}
    )
    acme = _mention(
        db_session,
        project,
        second,
        key="b",
        name="ACME",
        properties={"phone": "555-0100"},
        merge_into=acme,
        reader=(project, member),
    )
    assert acme.mention_count == 2
    report = _compare(db_session, project)
    assert report.ok, report.as_dict()
    assert report.origins["contributions"] == 1

    manual = _manual_entity(db_session, project, "Hand Made Inc", {"site": "North"})
    report = _compare(db_session, project)
    assert report.ok, report.as_dict()
    assert report.origins["created"] == 1

    update_entity_profile_overrides(
        db_session,
        manual,
        actor_id=None,
        authority="system",
        display_name="Hand Made Incorporated",
        summary="Edited summary",
        properties={"site": "South", "tier": "gold"},
    )
    apply_action_writeback(
        db_session,
        acme,
        properties={"review_status": "approved", "city": "Verona"},
        authority="system",
        actor_id=None,
        operation_run_id=None,
    )
    update_entity_profile_overrides(
        db_session, acme, actor_id=None, authority="system", properties={"city": "Madison East"}
    )
    report = _compare(db_session, project)
    assert report.ok, report.as_dict()
    assert report.layers_checked["profile_layers"] >= 2


def test_a_merge_that_folds_an_edit_and_its_split_rebuild_to_live(
    db_session: Session, project: Project
) -> None:
    scenario = build_scenario(
        db_session,
        project,
        Member({"team": "Ops"}, ["Acme"]),
        [Member({"phone": "1"}, ["Acme Corp"]), Member({"site": "North"}, [])],
    )
    update_entity_profile_overrides(
        db_session,
        scenario.members[0],
        actor_id=None,
        authority="system",
        properties={"rating": "A"},
    )
    update_entity_profile_overrides(
        db_session, scenario.survivor, actor_id=None, authority="system", summary="Own summary"
    )
    merge_all(db_session, project, scenario.decisions)
    merged = _compare(db_session, project)
    assert not [m for m in merged.mismatches if m.kind == "stale_fold"], merged.as_dict()
    assert merged.decisions_checked == 2
    assert merged.ok, merged.as_dict()

    split_off(db_session, project, scenario.decisions[0])
    split = _compare(db_session, project)
    assert split.ok, split.as_dict()


def test_changing_live_state_behind_the_ledger_is_reported_by_field(
    db_session: Session, project: Project
) -> None:
    manual = _manual_entity(db_session, project, "Hand Made Inc", {"site": "North"})
    update_entity_profile_overrides(
        db_session, manual, actor_id=None, authority="system", properties={"tier": "gold"}
    )
    assert _compare(db_session, project).ok

    with owner_role(db_session):
        db_session.execute(
            text(
                "UPDATE entity_profiles SET user_overrides = jsonb_set(user_overrides, "
                "'{properties,tier}', '\"bronze\"') WHERE entity_id = :id"
            ),
            {"id": manual.id},
        )
        db_session.execute(
            text("UPDATE entities SET aliases = aliases || ARRAY['Stray'] WHERE id = :id"),
            {"id": manual.id},
        )
    report = _compare(db_session, project)
    assert not report.ok
    assert {"user_overrides.properties.tier", "aliases"} <= _fields(report)
    dumped = str(report.as_dict())
    assert "bronze" not in dumped and "gold" not in dumped and "Stray" not in dumped


def test_a_deleted_ledger_row_makes_the_override_unexplained(
    db_session: Session, project: Project
) -> None:
    manual = _manual_entity(db_session, project, "Hand Made Inc", {})
    update_entity_profile_overrides(
        db_session, manual, actor_id=None, authority="system", summary="Hello"
    )
    with owner_role(db_session):
        db_session.execute(
            text(
                "DELETE FROM ontology_entity_contributions WHERE source_asset_id = :id "
                "AND contribution_key = 'summary'"
            ),
            {"id": manual.id},
        )
    report = _compare(db_session, project)
    assert "user_overrides.summary" in _fields(report)


def test_the_comparator_runs_in_a_read_only_transaction(database_url: str) -> None:
    engine = create_engine(database_url)
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            begin_read_only(connection, None)
            with pytest.raises((InternalError, OperationalError, ProgrammingError)):
                connection.execute(text("CREATE TEMP TABLE rebuild_must_not_write (id int)"))
        finally:
            transaction.rollback()
    engine.dispose()


_MENTIONS = [
    ("Acme", {"city": "Madison", "rank": 1, "phone": "1"}, "alpha"),
    ("Acme Corp", {"city": "Verona", "rank": 2, "fax": "9"}, "beta"),
    ("ACME Inc", {"city": "Madison", "note": ""}, "gamma"),
    ("Acme Co", {"rank": 3, "city": "Mad"}, "delta"),
]


def _project_in_order(
    session: Session, project: Project, member: User, order: tuple[int, ...], label: str
) -> Entity:
    """Four conflicting mentions of one record, projected in ``order``."""

    source_id = uuid.uuid4()
    entity_type = f"organization_{label}"
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=source_id,
        trigger_kind="test",
        projector_id="tabular_projector:test",
        write_scope="tabular_projector:test",
    )
    contributions = [
        upsert_source_entity_contribution(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            contribution_key=f"m{index}",
            extractor_id="tabular_projector",
            entity_type=entity_type,
            entity_name=name,
            entity_properties=properties,
            evidence_text=context,
            evidence_locator=None,
            projection_envelope=envelope,
        )
        for index, (name, properties, context) in enumerate(_MENTIONS)
    ]
    session.flush()
    entity: Entity | None = None
    with _as(project, member):
        for index in order:
            outcome = project_source_entity_contribution(
                session,
                contribution=contributions[index],
                merge_with_entity_id=entity.id if entity else None,
                force_create=entity is None,
                projection_envelope=envelope,
            )
            entity = outcome.entity
    assert entity is not None
    return entity


def test_every_processing_order_of_conflicting_mentions_gives_the_same_entity(
    db_session: Session, project: Project, member: User
) -> None:
    import itertools

    shown = set()
    for number, order in enumerate(itertools.permutations(range(len(_MENTIONS)))):
        entity = _project_in_order(db_session, project, member, order, str(number))
        db_session.refresh(entity)
        shown.add(
            (
                json.dumps(entity.properties, sort_keys=True),
                entity.context_summary,
                tuple(entity.aliases),
                entity.mention_count,
                tuple(entity.source_documents),
            )
        )
    assert len(shown) == 1
    properties, context, aliases, count, documents = shown.pop()
    assert context == "alpha | beta | gamma | delta"
    assert json.loads(properties) == {
        "city": "Madison; Verona",
        "rank": 1,
        "phone": "1",
        "fax": "9",
        "note": "",
    }
    assert count == 4 and not documents
    assert list(aliases) == sorted(name for name, _, _ in _MENTIONS)
    report = _compare(db_session, project)
    assert report.ok, report.as_dict()
    assert report.origins["contributions"] == 24


def test_the_cli_reads_the_project_as_its_operator(
    db_session: Session, project: Project, member: User
) -> None:
    """Every statement carries the named operator's identity.

    On prod a connection with no principal sees no records, so the CLI acts as
    an operator. Row policies then show it exactly what that operator may read:
    an operator of another tenant sees nothing, a project member sees and
    verifies the project.
    """

    _manual_entity(db_session, project, "Operator Visible Inc", {"site": "North"})
    elsewhere = create_tenant(db_session, name="Elsewhere", slug=f"elsewhere-{uuid.uuid4().hex}")
    outsider = User(
        tenant_id=elsewhere.id,
        email=f"outsider-{uuid.uuid4().hex}@test.local",
        display_name="Outsider",
        is_active=True,
    )
    db_session.add(outsider)
    db_session.flush()
    connection = db_session.connection()

    with operator_scope(outsider, outsider.tenant_id):
        assert rebuild_compare(connection, project.id).entities_scanned == 0

    with operator_scope(member, project.tenant_id):
        begin_read_only(connection, project.tenant_id)
        report = rebuild_compare(connection, project.id)
        assert report.entities_scanned >= 1
        assert report.ok, report.as_dict()
        with pytest.raises((InternalError, OperationalError, ProgrammingError)):
            connection.execute(text("CREATE TEMP TABLE rebuild_must_not_write (id int)"))
