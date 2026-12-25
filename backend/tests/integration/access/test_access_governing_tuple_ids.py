"""The tuples that govern a project are found through an index, with the same answer."""

from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.tests.support import tenant_vocabulary as tv

pytestmark = pytest.mark.integration

_PROBERS = (
    "lodge_private.stamp_bundle_access()",
    "lodge_private.on_entity_insert_bundle_access()",
    "public.lodge_project_has_access_tuples(uuid)",
    "public.lodge_project_unrestricted_access(uuid)",
    "public.lodge_project_copy_complete(uuid)",
    "public.lodge_model_history_review_floor(uuid)",
    "public.lodge_summary_inputs_open(uuid)",
)
_SCAN = (
    "SELECT t.id FROM access_tuples t "
    "WHERE lodge_access_project_governs(t.tenant_id, t.project_id, :p)"
)


def _insert_tuples(session: Session, *, tenant, project, count: int, label: str) -> None:
    session.execute(
        text(
            "INSERT INTO access_tuples(id, tenant_id, project_id, scope_requirements, markings, "
            "fingerprint) SELECT gen_random_uuid(), :t, :p, '[]', ARRAY[gen_random_uuid()], "
            ":label || i FROM generate_series(1, :n) i"
        ),
        {"t": tenant, "p": project, "n": count, "label": f"{label}-{uuid.uuid4()}-"},
    )


def _seed(owner_engine, *, crowd: int = 3):
    """p1 and p2 hold tuples, p3 holds none, and another organization holds some too."""
    world = tv.build_world(owner_engine, ("p1", "p2", "p3"))
    other = tv.build_world(owner_engine, ("x1",))
    with Session(owner_engine) as session:
        session.execute(text("ALTER TABLE access_tuples DISABLE TRIGGER USER"))
        _insert_tuples(
            session, tenant=world.tenant, project=world.projects["p1"], count=crowd, label="p1"
        )
        _insert_tuples(
            session, tenant=world.tenant, project=world.projects["p2"], count=2, label="p2"
        )
        _insert_tuples(
            session, tenant=other.tenant, project=other.projects["x1"], count=2, label="x1"
        )
        session.execute(text("ALTER TABLE access_tuples ENABLE TRIGGER USER"))
        session.execute(text("ANALYZE access_tuples"))
        session.commit()
    return world, other


def _governing(session: Session, project) -> tuple[set, set]:
    indexed = set(
        session.scalars(text("SELECT lodge_private.governing_tuple_ids(:p)"), {"p": project})
    )
    scanned = set(session.scalars(text(_SCAN), {"p": project}))
    return indexed, scanned


@pytest.mark.parametrize("shared", [False, True])
def test_the_indexed_set_matches_the_governs_decision_for_every_project(
    owner_engine, shared: bool
) -> None:
    world, other = _seed(owner_engine)
    if shared:
        with Session(owner_engine) as session:
            session.execute(
                text(
                    "INSERT INTO lodge_private.access_shared_tuple_projects(project_id) VALUES (:p)"
                ),
                {"p": world.projects["p3"]},
            )
            session.commit()
    with Session(owner_engine) as session:
        for project in (*world.projects.values(), *other.projects.values()):
            indexed, scanned = _governing(session, project)
            assert indexed == scanned, project
        p3, _ = _governing(session, world.projects["p3"])
        # A project that shares tuples is governed by its whole organization's
        # tuples, never by another organization's.
        assert len(p3) == (5 if shared else 0)


def test_no_access_function_scans_every_tuple_to_find_a_projects_own(owner_engine) -> None:
    with Session(owner_engine) as session:
        for signature in _PROBERS:
            definition = session.scalar(
                text("SELECT pg_get_functiondef(CAST(:s AS regprocedure))"), {"s": signature}
            )
            assert "lodge_access_project_governs(t.tenant_id, t.project_id" not in definition, (
                signature
            )
            assert "lodge_private.governing_tuple_ids(" in definition, signature


def _best_seconds(session: Session, statement: str, project) -> float:
    best = float("inf")
    for _ in range(5):
        started = time.perf_counter()
        session.execute(text(statement), {"p": project})
        best = min(best, time.perf_counter() - started)
    return best


def test_a_project_without_tuples_is_answered_without_walking_the_organizations_tuples(
    owner_engine,
) -> None:
    world, _ = _seed(owner_engine, crowd=5000)
    empty = world.projects["p3"]
    with Session(owner_engine) as session:
        assert (
            session.scalar(text("SELECT lodge_project_has_access_tuples(:p)"), {"p": empty})
            is False
        )
        scan = _best_seconds(session, f"SELECT EXISTS ({_SCAN})", empty)
        indexed = _best_seconds(session, "SELECT lodge_project_has_access_tuples(:p)", empty)
    assert indexed * 5 < scan, (indexed, scan)
