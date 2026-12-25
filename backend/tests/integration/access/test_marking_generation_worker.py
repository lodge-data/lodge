"""A marking change protects its lineage at commit, then the worker completes it in batches."""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.source_generation_work import BATCH
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup


def _fan(owner_engine, f, root, count):
    children = [uuid.uuid4() for _ in range(count)]
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO entities(id,tenant_id,project_id,entity_type,canonical_name,"
                "created_at,updated_at) SELECT id,:tenant,:project,'record','Fan child',"
                "now(),now() "
                "FROM unnest(CAST(:ids AS uuid[])) id"
            ),
            {"tenant": f.tenant, "project": f.project, "ids": children},
        )
        session.execute(
            text(
                "INSERT INTO asset_edges(id,tenant_id,upstream_kind,upstream_id,downstream_kind,"
                "downstream_id,edge_type) SELECT gen_random_uuid(),:tenant,'entity',:root,'entity',"
                "child,'derived_from' FROM unnest(CAST(:ids AS uuid[])) child"
            ),
            {"tenant": f.tenant, "root": root, "ids": children},
        )
        session.commit()
    return children


def _assign(engine, f, root, operations):
    with _as(engine, f) as session:
        saved = operator.assign_marking(
            session,
            f.project,
            f.marking,
            uuid.UUID(f.principal.principal_id),
            target_kind="entity",
            target_id=root,
            operations=operations,
        )
        session.commit()
    return saved


def _generation(owner_engine, root):
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT h.current_generation,g.work_id FROM lodge_private.access_source_heads h "
                "JOIN lodge_private.access_source_generations g ON g.id=h.current_generation "
                "WHERE h.adapter='marking' AND h.root_source_id=("
                "SELECT id FROM lodge_private.steward_markings WHERE target_id=:root "
                "ORDER BY created_at LIMIT 1)"
            ),
            {"root": root},
        ).one()


def _lease(owner_engine, work_id):
    with Session(owner_engine) as session:
        attempt = session.scalar(
            text(
                "UPDATE access_work SET status='running',attempts=attempts+1,"
                "lease_until=clock_timestamp()+interval '5 minutes' WHERE id=:id AND "
                "(status='queued' OR (status='running' AND lease_until<clock_timestamp())) "
                "RETURNING attempts"
            ),
            {"id": work_id},
        )
        session.commit()
    return attempt


def _step(owner_engine, generation, work_id, attempt, limit):
    with Session(owner_engine) as session:
        result = session.scalar(
            text("SELECT lodge_private.run_marking_generation_step(:g,:w,:a,:n)"),
            {"g": generation, "w": work_id, "a": attempt, "n": limit},
        )
        session.commit()
    return result


def _held(owner_engine, generation):
    with Session(owner_engine) as session:
        return session.scalar(
            text(
                "SELECT count(*) FROM lodge_private.access_record_holds WHERE "
                "source_kind='maintenance' AND rule_id=:g"
            ),
            {"g": generation},
        )


def _derived(owner_engine, f):
    with Session(owner_engine) as session:
        return session.scalar(
            text(
                "SELECT count(*) FROM lodge_private.steward_markings s JOIN "
                "lodge_private.marking_source_provenance p ON p.source_id=s.id "
                "WHERE s.project_id=:p AND s.removed_at IS NULL AND p.origin='derived'"
            ),
            {"p": f.project},
        )


def _denied(engine, f, ids, operation="agent"):
    with _as(engine, f) as session:
        return set(
            session.execute(
                text(
                    "SELECT target_id FROM lodge_denied_access_operations(:p,'entity',"
                    "CAST(:ids AS uuid[]),:operation)"
                ),
                {"p": f.project, "ids": ids, "operation": operation},
            )
            .scalars()
            .all()
        )


def _retire(engine, owner_engine, f, saved):
    """Withdraw the source so the fixture's lineage cleanup meets no live derived decision."""
    with _as(engine, f) as session:
        operator.remove_marking_assignment(
            session,
            f.project,
            uuid.UUID(saved["id"]),
            uuid.UUID(f.principal.principal_id),
            key_id=f.marking,
        )
        session.commit()
    _finish(owner_engine)


def _finish(owner_engine):
    while drain(lambda: Session(owner_engine), max_batches=5):
        pass


def test_marking_on_a_source_with_over_ten_thousand_downstream_nodes_completes_through_worker(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    root = _setup(owner_engine, f)
    children = _fan(owner_engine, f, root, 10_500)
    saved = _assign(engine, f, root, ["agent"])
    generation, work_id = _generation(owner_engine, root)
    # The source change committed with every lineage target already held and
    # nothing derived yet, so a read can never observe the unprotected window.
    assert _held(owner_engine, generation) == len(children)
    assert _derived(owner_engine, f) == 0
    assert _denied(engine, f, children[:25]) == set(children[:25])
    attempt = _lease(owner_engine, work_id)
    # Check a durable partial batch, then let the real worker reclaim the
    # expired attempt and finish the complete graph through its batch loop.
    while _derived(owner_engine, f) == 0:
        step = _step(owner_engine, generation, work_id, attempt, BATCH)
        assert step["state"] == "running"
        assert _held(owner_engine, generation) == len(children)
    assert 0 < _derived(owner_engine, f) < len(children)
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE access_work SET lease_until=clock_timestamp()-interval '1 second' "
                "WHERE id=:id"
            ),
            {"id": work_id},
        )
        session.commit()
    _finish(owner_engine)
    assert _derived(owner_engine, f) == len(children)
    assert _held(owner_engine, generation) == 0
    assert _denied(engine, f, children[:25]) == set(children[:25])
    with Session(owner_engine) as session:
        assert session.scalar(
            text(
                "SELECT published_at IS NOT NULL FROM lodge_private.access_source_generations "
                "WHERE id=:g"
            ),
            {"g": generation},
        )
    with Session(owner_engine) as session:
        processed, recorded, result = session.execute(
            text(
                "SELECT w.processed,p.handled,w.result FROM access_work w "
                "JOIN lodge_private.marking_generation_progress p ON p.generation_id=:g "
                "WHERE w.id=:w"
            ),
            {"g": generation, "w": work_id},
        ).one()
        assert processed == recorded == result["handled"]
    _retire(engine, owner_engine, f, saved)


def test_second_change_supersedes_the_first_and_keeps_its_holds_until_publication(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    root = _setup(owner_engine, f)
    children = _fan(owner_engine, f, root, 40)
    saved = _assign(engine, f, root, ["agent"])
    first, first_work = _generation(owner_engine, root)
    attempt = _lease(owner_engine, first_work)
    assert _step(owner_engine, first, first_work, attempt, 10)["state"] == "running"
    _assign(engine, f, root, ["export"])
    second, second_work = _generation(owner_engine, root)
    assert second != first
    assert _step(owner_engine, first, first_work, attempt, 10) == {"state": "stale"}
    # The superseded generation never publishes, and its holds remain.
    assert _held(owner_engine, first) == len(children)
    assert _held(owner_engine, second) == len(children)
    _finish(owner_engine)
    assert _held(owner_engine, first) == 0 and _held(owner_engine, second) == 0
    with Session(owner_engine) as session:
        published = dict(
            session.execute(
                text(
                    "SELECT id,published_at IS NOT NULL FROM "
                    "lodge_private.access_source_generations WHERE id IN (:a,:b)"
                ),
                {"a": first, "b": second},
            ).all()
        )
        operations = set(
            session.scalars(
                text(
                    "SELECT array_to_string(operations,',') FROM lodge_private.steward_markings "
                    "WHERE project_id=:p AND removed_at IS NULL AND id IN (SELECT source_id FROM "
                    "lodge_private.marking_source_provenance WHERE origin='derived')"
                ),
                {"p": f.project},
            )
        )
    assert published == {first: False, second: True}
    assert operations == {"agent,export"}
    assert _derived(owner_engine, f) == len(children)
    _retire(engine, owner_engine, f, saved)


def test_lost_lease_never_publishes_and_the_next_attempt_resumes(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    root = _setup(owner_engine, f)
    children = _fan(owner_engine, f, root, 30)
    saved = _assign(engine, f, root, ["agent"])
    generation, work_id = _generation(owner_engine, root)
    attempt = _lease(owner_engine, work_id)
    while True:
        step = _step(owner_engine, generation, work_id, attempt, 10)
        if step.get("phase") == "publish" or step["state"] == "published":
            break
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE access_work SET lease_until=clock_timestamp()-interval '1 second' "
                "WHERE id=:id"
            ),
            {"id": work_id},
        )
        session.commit()
    assert _step(owner_engine, generation, work_id, attempt, 10) == {"state": "stale"}
    assert _held(owner_engine, generation) == len(children)
    with Session(owner_engine) as session:
        assert not session.scalar(
            text(
                "SELECT published_at IS NOT NULL FROM lodge_private.access_source_generations "
                "WHERE id=:g"
            ),
            {"g": generation},
        )
    derived_before = _derived(owner_engine, f)
    resumed = _lease(owner_engine, work_id)
    assert resumed == attempt + 1
    assert _step(owner_engine, generation, work_id, attempt, 10) == {"state": "stale"}
    assert _step(owner_engine, generation, work_id, resumed, 10)["state"] == "published"
    assert _derived(owner_engine, f) == derived_before == len(children)
    assert _held(owner_engine, generation) == 0
    _retire(engine, owner_engine, f, saved)


def test_removal_holds_derived_targets_then_withdraws_them_in_batches(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    root = _setup(owner_engine, f)
    children = _fan(owner_engine, f, root, 45)
    saved = _assign(engine, f, root, ["agent"])
    _finish(owner_engine)
    assert _derived(owner_engine, f) == len(children)
    assert _denied(engine, f, children) == set(children)
    with _as(engine, f) as session:
        operator.remove_marking_assignment(
            session,
            f.project,
            uuid.UUID(saved["id"]),
            uuid.UUID(f.principal.principal_id),
            key_id=f.marking,
        )
        session.commit()
    generation, work_id = _generation(owner_engine, root)
    # Derived restrictions are still enforced and held until the worker withdraws them.
    assert _derived(owner_engine, f) == len(children)
    assert _held(owner_engine, generation) == len(children)
    attempt = _lease(owner_engine, work_id)
    while _step(owner_engine, generation, work_id, attempt, 10)["state"] != "published":
        assert _held(owner_engine, generation) == len(children)
    assert _derived(owner_engine, f) == 0
    assert _held(owner_engine, generation) == 0
    assert _denied(engine, f, children) == set()
    with Session(owner_engine) as session:
        assert not session.scalar(
            text(
                "SELECT count(*) FROM lodge_private.steward_markings WHERE project_id=:p "
                "AND removed_at IS NULL"
            ),
            {"p": f.project},
        )


def test_copied_source_fanout_uses_the_same_durable_batch_budget(
    engine, owner_engine, access_fixture
):
    from backend.modules.permissions.data_access.marking_lineage import copy_marking_sources

    f = access_fixture
    root = _setup(owner_engine, f)
    children = _fan(owner_engine, f, root, 35)
    with Session(owner_engine) as session:
        session.execute(text("DELETE FROM asset_edges WHERE upstream_id=:id"), {"id": root})
        session.commit()
    saved = _assign(engine, f, root, ["agent"])
    _finish(owner_engine)
    with _as(engine, f) as session:
        for child in children:
            copy_marking_sources(
                session, project_id=f.project, kind="entity", source_id=root, target_id=child
            )
        session.commit()
    generation, work_id = _generation(owner_engine, root)
    attempt = _lease(owner_engine, work_id)
    saw_copy_checkpoint = False
    while True:
        step = _step(owner_engine, generation, work_id, attempt, 10)
        if step["state"] == "published":
            break
        assert step["state"] == "running"
        assert step["handled"] <= 10
        with Session(owner_engine) as session:
            copied = session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.marking_generation_frontier "
                    "WHERE generation_id=:g AND source_id<>CAST(:root AS uuid)"
                ),
                {"g": generation, "root": saved["id"]},
            )
            cursor = session.scalar(
                text(
                    "SELECT copy_cursor FROM lodge_private.marking_generation_frontier "
                    "WHERE generation_id=:g AND source_id=CAST(:root AS uuid)"
                ),
                {"g": generation, "root": saved["id"]},
            )
        if cursor is not None and 0 < copied < len(children):
            saw_copy_checkpoint = True
    assert saw_copy_checkpoint
    assert _held(owner_engine, generation) == 0
    assert _denied(engine, f, children) == set(children)
    _retire(engine, owner_engine, f, saved)


def test_propagation_jobs_expose_progress_cancel_and_current_generation_retry(
    engine, owner_engine, access_fixture
):
    import pytest
    from sqlalchemy.exc import DBAPIError

    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    root = _setup(owner_engine, f, flags=("assign",))
    children = _fan(owner_engine, f, root, 20)
    saved = _assign(engine, f, root, ["agent"])
    generation, work_id = _generation(owner_engine, root)
    with _as(engine, f) as session:
        job = operator.get_marking_job(session, f.project, f.marking, actor, work_id)
        assert job["status"] == "queued" and job["cursor"] == "Source restrictions queued"
        assert work_id in {
            uuid.UUID(row["id"])
            for row in operator.list_marking_jobs(session, f.project, f.marking, actor)["jobs"]
        }
        assert operator.cancel_marking_job(session, f.project, f.marking, actor, work_id)
        session.commit()
    assert _held(owner_engine, generation) == len(children)
    assert _denied(engine, f, children) == set(children)
    with _as(engine, f) as session:
        assert operator.retry_marking_job(session, f.project, f.marking, actor, work_id)
        session.commit()
    from backend.modules.permissions.data_access import work

    with Session(owner_engine) as session:
        assert work.get_job(session, f.project, work_id)["kind"] == "source_propagate"
        assert work.cancel(session, f.project, work_id)
        assert work.get_job(session, f.project, work_id)["status"] == "cancelled"
        assert work.retry(session, f.project, work_id)
        session.commit()
    _assign(engine, f, root, ["export"])
    with Session(owner_engine) as session:
        assert not work.retry(session, f.project, work_id)
        session.commit()
    with _as(engine, f) as session:
        with pytest.raises(DBAPIError, match="source changed"):
            operator.retry_marking_job(session, f.project, f.marking, actor, work_id)
        session.rollback()
        with pytest.raises(DBAPIError, match="unavailable"):
            operator.get_marking_job(session, f.project, f.first, actor, work_id)
        session.rollback()
    _finish(owner_engine)
    with _as(engine, f) as session:
        latest, latest_work = _generation(owner_engine, root)
        job = operator.get_marking_job(session, f.project, f.marking, actor, latest_work)
        assert job["status"] == "succeeded"
        assert job["cursor"] == "Source restrictions applied"
        assert job["processed"] > 0 and _held(owner_engine, latest) == 0
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE access_key_authorities SET may_remove=true WHERE key_id=:k"),
            {"k": f.marking},
        )
        session.commit()
    _retire(engine, owner_engine, f, saved)


def test_pending_generation_does_not_allow_an_unapproved_edge_withdrawal(
    engine, owner_engine, access_fixture
):
    import pytest
    from sqlalchemy.exc import DBAPIError
    from sqlmodel import select

    from backend.models.assets.edges import AssetEdge
    from backend.modules.lineage.service.edges import delete_edge

    f = access_fixture
    root = _setup(owner_engine, f, flags=("assign",))
    children = _fan(owner_engine, f, root, 2)
    saved = _assign(engine, f, root, ["agent"])
    generation, _ = _generation(owner_engine, root)
    assert _held(owner_engine, generation) == 2 and _derived(owner_engine, f) == 0
    with _as(engine, f) as session:
        edge = session.scalar(select(AssetEdge).where(AssetEdge.upstream_id == root))
        with pytest.raises(DBAPIError, match="Current marking removal authority"):
            delete_edge(session, edge)
        session.rollback()
    assert _held(owner_engine, generation) == 2
    assert _denied(engine, f, children) == set(children)
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE access_key_authorities SET may_remove=true WHERE key_id=:k"),
            {"k": f.marking},
        )
        session.commit()
    _retire(engine, owner_engine, f, saved)
