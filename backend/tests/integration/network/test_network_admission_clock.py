"""Append-only statement clocks preserve MVCC and never rewrite hot journal rows."""

import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.tests.support.test_database import RUNTIME_ROLE

pytestmark = pytest.mark.integration


@contextmanager
def _owner(engine, *, commit=False):
    with engine.connect() as connection:
        connection.execute(text("SET ROLE NONE"))
        connection.commit()
        try:
            yield connection
            if commit:
                connection.commit()
        finally:
            connection.rollback()


def _clock(connection, project):
    return connection.scalar(
        text(
            "SELECT jsonb_build_array(coalesce(max(id),0),count(*)) "
            "FROM lodge_private.network_analysis_changes WHERE project_id=:p"
        ),
        {"p": project},
    )


def _change(connection, project):
    connection.execute(
        text("INSERT INTO lodge_private.network_analysis_changes(project_id) VALUES(:p) "),
        {"p": project},
    )


def test_repeat_writes_append_without_rewriting_the_journal(engine, owner_engine):
    project = uuid.uuid4()
    with _owner(owner_engine) as writer:
        _change(writer, project)
        before = _clock(writer, project)
        first_id = before[0]
        tuple_before = writer.execute(
            text(
                "SELECT ctid::text,xmin::text FROM lodge_private.network_analysis_changes "
                "WHERE id=:id"
            ),
            {"id": first_id},
        ).one()
        writer.execute(
            text(
                "DO $probe$ BEGIN FOR n IN 1..2000 LOOP "
                "INSERT INTO lodge_private.network_analysis_changes(project_id) "
                f"VALUES('{project}'::uuid); "
                "END LOOP; END $probe$"
            )
        )
        after = _clock(writer, project)
        assert before[1] == 1 and after[1] == 2001
        assert after[0] > before[0]
        assert (
            writer.execute(
                text(
                    "SELECT ctid::text,xmin::text FROM lodge_private.network_analysis_changes "
                    "WHERE id=:id"
                ),
                {"id": first_id},
            ).one()
            == tuple_before
        )
        writer.rollback()


def test_writer_clock_cannot_reaccept_an_earlier_token_after_commit(engine, owner_engine):
    project = uuid.uuid4()
    try:
        with _owner(owner_engine) as writer:
            _change(writer, project)
            first = _clock(writer, project)
            _change(writer, project)
            second = _clock(writer, project)
            writer.commit()
        with _owner(owner_engine) as reader:
            committed = _clock(reader, project)
            assert committed == second and committed != first
            assert _clock(reader, project) == committed
    finally:
        with _owner(owner_engine, commit=True) as cleanup:
            cleanup.execute(
                text("DELETE FROM lodge_private.network_analysis_changes WHERE project_id=:p"),
                {"p": project},
            )


def test_full_rollback_and_savepoint_restore_exact_prior_clock(engine, owner_engine):
    project = uuid.uuid4()
    with _owner(owner_engine) as writer:
        original = _clock(writer, project)
        _change(writer, project)
        before = _clock(writer, project)
        savepoint = writer.begin_nested()
        _change(writer, project)
        changed = _clock(writer, project)
        savepoint.rollback()
        after = _clock(writer, project)
        assert after == before and after != changed
        writer.rollback()
        assert _clock(writer, project) == original


def test_other_projects_and_prior_backend_sequence_state_do_not_move_a_reader_clock(
    engine, owner_engine
):
    first, other = uuid.uuid4(), uuid.uuid4()
    try:
        with _owner(owner_engine) as backend:
            _change(backend, first)
            backend.commit()
            committed = _clock(backend, first)
            _change(backend, other)
            assert _clock(backend, first) == committed
            backend.commit()
            assert _clock(backend, first) == committed
    finally:
        with _owner(owner_engine, commit=True) as cleanup:
            cleanup.execute(
                text(
                    "DELETE FROM lodge_private.network_analysis_changes WHERE project_id IN (:a,:b)"
                ),
                {"a": first, "b": other},
            )


def test_compaction_checkpoint_stays_identical_after_commit(engine, owner_engine):
    project = uuid.uuid4()
    try:
        with _owner(owner_engine, commit=True) as writer:
            writer.execute(
                text(
                    "INSERT INTO lodge_private.network_analysis_changes(project_id,xact_id) "
                    "SELECT :p,-entry FROM generate_series(1,1025) entry"
                ),
                {"p": project},
            )
        with _owner(owner_engine) as reader:
            reader.execute(
                text("SELECT lodge_private.compact_network_analysis_changes(:p)"), {"p": project}
            )
            inside = _clock(reader, project)
            assert inside[1] == 1
            reader.commit()
            assert _clock(reader, project) == inside
    finally:
        with _owner(owner_engine, commit=True) as cleanup:
            cleanup.execute(
                text("DELETE FROM lodge_private.network_analysis_changes WHERE project_id=:p"),
                {"p": project},
            )


def test_runtime_cannot_read_or_advance_the_private_clock(db_session, owner_engine):
    with _owner(owner_engine) as owner:
        for permission in ("USAGE", "SELECT", "UPDATE"):
            assert not owner.scalar(
                text(
                    "SELECT has_sequence_privilege(:role,"
                    "'lodge_private.network_analysis_changes_id_seq',:permission)"
                ),
                {"role": RUNTIME_ROLE, "permission": permission},
            )
    with pytest.raises(DBAPIError), db_session.begin_nested():
        _clock(db_session, uuid.uuid4())
    with pytest.raises(DBAPIError), db_session.begin_nested():
        _change(db_session, uuid.uuid4())


def test_bulk_source_statement_appends_once_for_each_affected_project(db_session, project):
    from backend.models.knowledge.entities import Entity
    from backend.models.projects.projects import Project
    from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
    from backend.tests.support.database_roles import owner_role

    other = Project(tenant_id=project.tenant_id, owner_id=project.owner_id, name="Other graph")
    with owner_role(db_session):
        db_session.add(other)
        db_session.flush()
        projections = [
            NetworkGraphProjection(
                tenant_id=p.tenant_id,
                project_id=p.id,
                graph_signature="bulk-clock",
                layout_algorithm="test",
                node_count=500,
            )
            for p in (project, other)
        ]
        db_session.add_all(projections)
        db_session.add_all(
            [
                Entity(
                    tenant_id=p.tenant_id,
                    project_id=p.id,
                    entity_type="record",
                    canonical_name=f"Bulk record {index}",
                )
                for p in (project, other)
                for index in range(500)
            ]
        )
        db_session.flush()
        before = {p.id: _clock(db_session, p.id) for p in (project, other)}
        changed = db_session.execute(
            text("""
            INSERT INTO network_graph_projection_nodes
                (id,created_at,updated_at,tenant_id,projection_id,entity_id,
                 x,y,degree,pagerank,betweenness,community,lod_rank)
            SELECT gen_random_uuid(),now(),now(),e.tenant_id,p.id,e.id,
                0,0,0,0,0,0,row_number() OVER(PARTITION BY p.id ORDER BY e.id)
            FROM entities e JOIN network_graph_projections p ON p.project_id=e.project_id
            WHERE p.id IN (:first,:second)
        """),
            {"first": projections[0].id, "second": projections[1].id},
        )
        assert changed.rowcount == 1000
        for p in (project, other):
            after = _clock(db_session, p.id)
            assert after[1] == before[p.id][1] + 1
            assert after[0] > before[p.id][0]


def test_100k_statement_long_transaction_clock_and_compactor_mechanism(db_session, project, capsys):
    """Mechanism cost on local Postgres, not customer-scale or production latency."""
    import json

    from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
    from backend.tests.support.database_roles import owner_role

    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="clock-cost",
        layout_algorithm="test",
    )
    with owner_role(db_session):
        db_session.add(projection)
        db_session.flush()
        db_session.execute(text("SET LOCAL statement_timeout='30s'"))
        # Every inner INSERT is a separate SQL statement using the actual logged,
        # indexed journal. Identity reads call the unchanged production compactor.
        db_session.execute(
            text(f"""
            DO $probe$
            DECLARE started timestamptz:=clock_timestamp(); phase timestamptz;
                current text; repeated text; tokens text[]:=ARRAY[]::text[];
                read_seconds float8:=0; remaining bigint;
            BEGIN
                FOR n IN 1..100000 LOOP
                    INSERT INTO lodge_private.network_analysis_changes(project_id)
                        VALUES('{project.id}'::uuid);
                    IF n%1000=0 THEN
                        phase:=clock_timestamp();
                        current:=lodge_network_binary_admission_identity('{projection.id}'::uuid);
                        repeated:=lodge_network_binary_admission_identity('{projection.id}'::uuid);
                        read_seconds:=read_seconds+extract(epoch FROM clock_timestamp()-phase);
                        IF current IS NULL OR current=ANY(tokens)
                            OR current IS DISTINCT FROM repeated THEN
                            RAISE EXCEPTION 'Statement clock reused an earlier admission';
                        END IF;
                        tokens:=array_append(tokens,current);
                    END IF;
                END LOOP;
                SELECT count(*) INTO remaining FROM lodge_private.network_analysis_changes
                    WHERE project_id='{project.id}'::uuid;
                IF remaining>2000 THEN
                    RAISE EXCEPTION 'Clock compaction did not bound retained rows';
                END IF;
                PERFORM set_config('lodge.clock_probe',jsonb_build_object(
                    'scope','local logged mechanism only','statements',100000,'identity_reads',200,
                    'retained_rows',remaining,
                    'total_seconds',extract(epoch FROM clock_timestamp()-started),
                    'identity_and_compactor_seconds',read_seconds)::text,true);
            END $probe$;
        """)
        )
        report = json.loads(db_session.scalar(text("SELECT current_setting('lodge.clock_probe')")))
        assert report["statements"] == 100000 and report["identity_reads"] == 200
        with capsys.disabled():
            print("CLOCK_MECHANISM_PROBE=" + json.dumps(report, sort_keys=True))
