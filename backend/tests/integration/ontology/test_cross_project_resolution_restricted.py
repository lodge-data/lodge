"""A cross-project run never matches a target record its initiator may not read.

The roster project restricts one of its people behind an access key. The worker
reads without row-level security, so the run must leave that record out of
blocking, adjudication, candidates, decisions and counts for an initiator who
does not hold the key, and may match it for one who does. The world is committed
so the restriction is written as the schema owner, as an owning project would.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.api.admin_entity.resolution import (
    accept_resolution_decision,
    list_resolution_decisions,
    reject_resolution_decision,
)
from backend.api.admin_entity.resolution_serialization import (
    DecisionAcceptBody,
    DecisionRejectBody,
)
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_SUPERSEDED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.resolution.decision_queries import (
    supersede_stale_open_decisions,
)
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_project_read_access import _define_scope
from backend.tests.integration.ontology.test_cross_project_resolution import (
    _SOURCE_CAPS,
    LINK,
    Pair,
    _auth,
    _member,
    _run,
)
from backend.tests.integration.ontology.test_cross_project_resolution import (
    _skip_post_commit_vacuum as _skip_post_commit_vacuum,
)
from backend.tests.integration.ontology.test_cross_project_resolution import pair as pair
from backend.tests.support.database_fixtures import (
    FIXTURE_READER,
    _route_control_sessions_to_test_factory,
    ensure_fixture_reader,
)
from backend.tests.support.project_read_world import add_user

pytestmark = pytest.mark.integration


@pytest.fixture
def db_session(engine, owner_engine, monkeypatch):
    """A committing session; the projects it created are deleted afterwards."""
    from backend.core.db import session as db_session_module

    ensure_fixture_reader(owner_engine)
    monkeypatch.setattr(db_session_module, "_session_factory", lambda: Session(engine))
    _route_control_sessions_to_test_factory(monkeypatch)
    with principal_scope(FIXTURE_READER), Session(engine) as session:
        yield session
    _delete_committed_world(owner_engine)


def _delete_committed_world(owner_engine) -> None:
    """Delete the linking project before the roster it links into, then retire the user."""

    with owner_engine.begin() as connection:
        users = list(
            connection.execute(
                text("SELECT id FROM users WHERE email = 'admin@test.local'")
            ).scalars()
        )
        projects = connection.execute(
            text(
                "SELECT id FROM projects WHERE owner_id = ANY(CAST(:users AS uuid[])) "
                "ORDER BY (name = 'AcmeStats'), id"
            ),
            {"users": users},
        ).scalars()
        for project_id in list(projects):
            # Run events outlive their project (project_id is set null), so other
            # tests counting events would see them.
            connection.execute(
                text(
                    "DELETE FROM domain_events WHERE project_id = :id OR asset_id IN "
                    "(SELECT id FROM entity_resolution_runs WHERE project_id = :id)"
                ),
                {"id": project_id},
            )
            connection.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})
        connection.execute(
            text(
                "UPDATE users SET email = 'retired-' || id::text || '@test.local' "
                "WHERE id = ANY(CAST(:users AS uuid[]))"
            ),
            {"users": users},
        )


def _restrict(owner_engine, w: Pair, name: str, *, source: bool = False) -> uuid.UUID:
    """Restrict one member of the pair and return its access tuple."""

    project = w.project if source else w.hub
    dimension, keys = _define_scope(
        owner_engine, type("W", (), {"tenant": project.tenant_id, "project_a": project.id}), "x"
    )
    with Session(owner_engine) as session:
        tuple_id = intern_requirements(
            session,
            project.id,
            AccessRequirements(frozenset({ScopeRequirement(dimension, frozenset({keys["x"]}))})),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
            {"tuple": tuple_id, "id": (w.io if source else w.roster)[name].id},
        )
        session.commit()
    return tuple_id


def _holder(owner_engine, w: Pair, tuple_id: uuid.UUID) -> uuid.UUID:
    """A tenant administrator who holds the restricted record's access tuple."""

    person = uuid.uuid4()
    with owner_engine.begin() as connection:
        add_user(connection, person, w.hub.tenant_id, admin=True)
        connection.execute(
            text(
                "INSERT INTO principal_visible_tuples "
                "(tenant_id, project_id, principal_kind, principal_id, tuple_id) "
                "VALUES (:tenant, :project, 'user', :person, :tuple)"
            ),
            {
                "tenant": w.hub.tenant_id,
                "project": w.hub.id,
                "person": str(person),
                "tuple": tuple_id,
            },
        )
    return person


def _execute_as_worker(owner_engine, run_id: uuid.UUID) -> EntityResolutionRun:
    """Run it the way the worker does: on a connection row-level security does not filter."""

    with Session(owner_engine) as worker:
        execute_queued_resolution_run(
            worker, run_id=run_id, progress_session_factory=lambda: Session(owner_engine)
        )
    with Session(owner_engine) as reader:
        return reader.get(EntityResolutionRun, run_id)


def _touched(owner_engine, run_id: uuid.UUID) -> set[uuid.UUID]:
    with Session(owner_engine) as session:
        return _referenced(session, run_id)


def _referenced(session: Session, run_id: uuid.UUID) -> set[uuid.UUID]:
    candidates = session.exec(
        select(EntityResolutionCandidate.candidate_entity_id).where(
            col(EntityResolutionCandidate.run_id) == run_id
        )
    ).all()
    decisions = session.exec(
        select(EntityResolutionDecision.candidate_entity_id).where(
            col(EntityResolutionDecision.resolution_run_id) == run_id
        )
    ).all()
    links = session.exec(
        select(EntityRelationship.to_entity_id).where(
            col(EntityRelationship.relationship_type) == LINK
        )
    ).all()
    return {*candidates, *decisions, *links}


def test_a_restricted_target_record_is_matched_only_for_an_initiator_who_may_read_it(
    db_session: Session, owner_engine, pair: Pair
) -> None:
    w = pair
    tuple_id = _restrict(owner_engine, w, "Cara Diaz")
    holder = _holder(owner_engine, w, tuple_id)
    hidden = w.roster["Cara Diaz"].id
    try:
        # The project owner administers both projects but holds no key to the record.
        run = _execute_as_worker(owner_engine, _run(db_session, w).id)
        assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
        assert hidden not in _touched(owner_engine, run.id)
        assert run.counts["links_created"] == 1

        seen = _execute_as_worker(owner_engine, _run(db_session, w, actor=holder).id)
        assert seen.status == RESOLUTION_RUN_COMPLETED, seen.error_text
        assert hidden in _touched(owner_engine, seen.id)
        assert seen.counts["links_created"] == 1
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM principal_visible_tuples WHERE principal_id = :person"),
                {"person": str(holder)},
            )


def test_a_steward_pages_the_queue_links_one_pair_and_rejects_another_through_the_routes(
    db_session: Session, owner_engine, pair: Pair
) -> None:
    w = pair
    run = _execute_as_worker(owner_engine, _run(db_session, w, apply=False).id)
    assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
    review = [*_SOURCE_CAPS, "ontology.identity_resolution.read"]
    steward = _member(db_session, (w.project, review), (w.hub, ["ontology.data.read"]))
    source_only = _member(db_session, (w.project, review))

    def as_person(person: uuid.UUID):
        return tenant_scope(w.project.tenant_id), principal_scope(
            AccessPrincipal("user", str(person))
        )

    def page(person: uuid.UUID, offset: int) -> list:
        scope, principal = as_person(person)
        with scope, principal:
            return list_resolution_decisions(
                BackgroundTasks(),
                project_id=w.project.id,
                status_filter=None,
                entity_type=None,
                limit=2,
                offset=offset,
                user=_auth(person),
            )

    # The pairs name records the source-only steward cannot read: no page holds them,
    # and the steward who reads both sides pages through all three without a gap.
    assert page(source_only, 0) == [] and page(source_only, 2) == []
    first, second = page(steward, 0), page(steward, 2)
    assert (len(first), len(second)) == (2, 1)
    assert len({row.id for row in [*first, *second]}) == 3

    linked, rejected = first[0], first[1]
    scope, principal = as_person(source_only)
    with scope, principal, pytest.raises(HTTPException) as hidden:
        accept_resolution_decision(
            linked.id,
            DecisionAcceptBody(keeper_entity_id=linked.source_entity_id),
            user=_auth(source_only),
        )
    assert hidden.value.status_code == 404

    scope, principal = as_person(steward)
    with scope, principal:
        result = accept_resolution_decision(
            linked.id,
            DecisionAcceptBody(keeper_entity_id=linked.source_entity_id),
            user=_auth(steward),
        )
        refused = reject_resolution_decision(
            rejected.id, DecisionRejectBody(note="different people"), user=_auth(steward)
        )
    assert result.type == "link_result"
    assert (result.from_entity_id, result.to_entity_id) == (
        linked.source_entity_id,
        linked.candidate_entity_id,
    )
    assert refused.status == "rejected"
    with Session(owner_engine) as reader:
        links = set(
            reader.exec(
                select(EntityRelationship.from_entity_id, EntityRelationship.to_entity_id).where(
                    col(EntityRelationship.relationship_type) == LINK
                )
            ).all()
        )
    assert (linked.source_entity_id, linked.candidate_entity_id) in links
    assert (rejected.source_entity_id, rejected.candidate_entity_id) not in links


def test_a_reviewer_who_cannot_see_a_record_leaves_its_decision_open(
    db_session: Session, owner_engine, pair: Pair
) -> None:
    w = pair
    hidden, archived = w.roster["Cara Diaz"].id, w.roster["Ana Ruiz"].id
    tenant_id, project_id = w.project.tenant_id, w.project.id
    tuple_id = _restrict(owner_engine, w, "Cara Diaz")
    holder = _holder(owner_engine, w, tuple_id)
    try:
        run = _execute_as_worker(owner_engine, _run(db_session, w, actor=holder, apply=False).id)
        assert run.status == RESOLUTION_RUN_COMPLETED, run.error_text
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE entities SET archived_at = now() WHERE id = :id"),
                {"id": archived},
            )
        review = [*_SOURCE_CAPS, "ontology.identity_resolution.read"]
        steward = _member(db_session, (w.project, review), (w.hub, ["ontology.data.read"]))

        # The queue's hygiene sweep runs as the reviewer who opened it.
        reviewer = AccessPrincipal("user", str(steward))
        with tenant_scope(tenant_id), principal_scope(reviewer):
            supersede_stale_open_decisions(db_session, tenant_id=tenant_id, project_id=project_id)
            db_session.commit()

        with Session(owner_engine) as reader:
            status = {
                row.candidate_entity_id: row.status
                for row in reader.exec(
                    select(EntityResolutionDecision).where(
                        col(EntityResolutionDecision.project_id) == project_id
                    )
                ).all()
            }
        # A record the reviewer cannot see is not a retired one.
        assert status[hidden] == RESOLUTION_DECISION_PROPOSED
        # A record they can see archived still closes its decision.
        assert status[archived] == RESOLUTION_DECISION_SUPERSEDED
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM principal_visible_tuples WHERE principal_id = :person"),
                {"person": str(holder)},
            )


def test_identity_profile_applies_each_readers_live_property_grants(
    db_session, engine, owner_engine, pair
):
    from starlette.requests import Request

    from backend.api.ontology.entities import get_entity

    source = pair.io["Ana Ruiz"].id
    target = pair.roster["Ana Ruiz"].id
    tenant, owner = pair.project.tenant_id, pair.project.owner_id
    run = _run(db_session, pair)
    assert _execute_as_worker(owner_engine, run.id).status == "completed"
    tuple_id = _restrict(owner_engine, pair, "Cara Diaz")
    holder = _holder(owner_engine, pair, tuple_id)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE relationship_type_definitions SET identifies_same_entity=true "
                "WHERE project_id=:p AND name=:n"
            ),
            {"p": pair.project.id, "n": LINK},
        )
        connection.execute(
            text("""
            INSERT INTO entity_restricted_properties
                (tenant_id, project_id, entity_id, property_name, value, access_tuple_id)
            VALUES (:tenant, :project, :entity, 'note', '"test note"'::jsonb, :t)
        """),
            {"tenant": tenant, "project": pair.hub.id, "entity": target, "t": tuple_id},
        )
    request = Request({"type": "http", "headers": [], "client": ("test", 80)})

    def review_note(person):
        with tenant_scope(tenant), principal_scope(AccessPrincipal("user", str(person))):
            decisions = list_resolution_decisions(
                BackgroundTasks(),
                project_id=pair.project.id,
                entity_type=None,
                status_filter=None,
                limit=20,
                offset=0,
                user=_auth(person, admin=True),
            )
            decision = next(item for item in decisions if item.candidate_entity_id == target)
            return decision.candidate_entity_snapshot["properties"].get("note")

    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE entity_resolution_decisions SET candidate_entity_snapshot = "
                """'{"properties":{"note":"stale private note"}}'::jsonb """
                "WHERE candidate_entity_id = :target"
            ),
            {"target": target},
        )
    assert review_note(holder) == "test note"
    assert review_note(owner) is None

    def read(person):
        with (
            tenant_scope(tenant),
            principal_scope(AccessPrincipal("user", str(person))),
        ):
            return get_entity(
                source,
                request,
                project_id=pair.project.id,
                resolved_project_id=pair.hub.id,
                relationship_limit=10,
                facet_depth=1,
                facet_limit=10,
                user=_auth(person, admin=True),
            )["resolved_records"]

    limited = read(owner)
    assert [r["id"] for r in limited] == [target]
    assert "note" not in limited[0]["properties"]
    assert read(holder)[0]["properties"]["note"] == "test note"
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM principal_visible_tuples WHERE principal_id=:p AND tuple_id=:t"),
            {"p": str(holder), "t": tuple_id},
        )
    assert "note" not in read(holder)[0]["properties"]
    assert review_note(holder) is None


def test_review_pages_fill_after_an_internal_record_becomes_private(db_session, owner_engine, pair):
    run = _execute_as_worker(owner_engine, _run(db_session, pair, apply=False).id)
    assert run.status == RESOLUTION_RUN_COMPLETED
    _restrict(owner_engine, pair, "Cara Diaz", source=True)
    reader = _member(
        db_session,
        (pair.project, [*_SOURCE_CAPS, "ontology.identity_resolution.read"]),
        (pair.hub, ["ontology.data.read"]),
    )
    with (
        tenant_scope(pair.project.tenant_id),
        principal_scope(AccessPrincipal("user", str(reader))),
    ):
        rows = list_resolution_decisions(
            BackgroundTasks(),
            project_id=pair.project.id,
            entity_type=None,
            status_filter=None,
            limit=2,
            offset=0,
            user=_auth(reader),
        )
    assert {row.source_entity_id for row in rows} == {
        pair.io["Ana Ruiz"].id,
        pair.io["Ben Cole"].id,
    }


def test_the_target_embedding_refresh_sends_only_records_the_initiator_reads(
    db_session, owner_engine, pair, monkeypatch
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.ontology.identity_resolution.candidates import embedding_reconciliation
    from backend.tests.integration.modeling.test_cross_project_resolution_embeddings import (
        EMBEDDING_SETTINGS,
        MODEL_VERSION,
        _embedded,
        fake_embed,
    )
    from backend.tests.integration.ontology.test_cross_project_resolution import _scope

    w = pair
    sent: list[str] = []

    def recording_embed(texts, **kwargs):
        sent.extend(texts)
        return fake_embed(texts, **kwargs)

    monkeypatch.setattr(
        embedding_reconciliation,
        "entity_embedder_from_blocking_config",
        lambda *_args, **_kwargs: (recording_embed, MODEL_VERSION),
    )
    cara, ana, roster_size = w.roster["Cara Diaz"].id, w.roster["Ana Ruiz"].id, len(w.roster)
    _restrict(owner_engine, w, "Cara Diaz")
    w.contract.splink_blocking_config = dict(EMBEDDING_SETTINGS)
    db_session.commit()

    # The worker's connection is not filtered by row-level security: the pool is.
    with Session(owner_engine) as worker, selected_branch_scope(None):
        stats = embedding_reconciliation.run_resolution_embedding_preflight(
            worker,
            tenant_id=w.hub.tenant_id,
            project_id=w.hub.id,
            contract=worker.get(type(w.contract), w.contract.id),
            pool=_scope(w).target_pool(),
        )
        embedded = set(_embedded(worker, w.hub.id))

    assert stats["entities"] == roster_size - 1
    assert cara not in embedded
    assert ana in embedded
    assert not any("Cara Diaz" in rendered for rendered in sent)
