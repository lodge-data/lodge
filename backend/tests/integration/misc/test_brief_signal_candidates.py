"""Name-scanned card signals follow the selected project and branch."""

import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.insights.signal_candidates import signal_candidates
from backend.tests.integration.ontology.test_entity_brief_window import _entity
from backend.tests.support.read_cache import commit_boundary

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("pattern", "matching_name"),
    [
        (
            "Internationalization corridor forecast complete",
            "Internationalization corridor forecast complete",
        ),
        (
            "The public report from the daily newsroom concerns Internationalization",
            "The public report from the daily newsroom concerns Internationalization",
        ),
        ("A" * 128 + " forecast complete", "A" * 128 + " forecast complete"),
        (
            r"Internationalization_%\corridor forecast complete",
            r"Internationalization_%\corridor forecast complete",
        ),
        (
            "!:-/" * 12 + "Internationalization corridor forecast complete",
            "!:-/" * 12 + "Internationalization corridor forecast complete",
        ),
        ("_%-/" * 12 + " an of at", "_%-/" * 12 + " an of at"),
        (
            "İSTANBUL internationalization corridor notice",
            "istanbul internationalization corridor notice",
        ),
        ("ΟΣ internationalization corridor notice", "οσ internationalization corridor notice"),
        (
            "ΑΑΑΑΑΑΑΑΑΑΑΣΑΑΑΑΑΑΑΑΑΑΑΑΑΑΑΑΑΑΑΑΑΑΑ",
            "ααααααααααασααααααααααααααααααααααα",
        ),
    ],
)
def test_long_name_anchor_cannot_admit_partial_matches_or_spend_the_window(
    db_session: Session, project: Project, pattern: str, matching_name: str
) -> None:
    subject = _entity(db_session, project, "place", pattern)
    match = _entity(db_session, project, "news_item", f"Update: {matching_name}")
    match.valid_from = datetime.now(timezone.utc) - timedelta(days=1)
    db_session.add(match)
    for index in range(55):
        _entity(db_session, project, "news_item", f"{matching_name[:32]} unrelated update {index}")
    db_session.commit()

    candidate_parameters = []

    def capture(_connection, _cursor, _statement, parameters, _context, _many):
        if isinstance(parameters, dict) and "candidate_matchers" in parameters:
            candidate_parameters.extend(parameters["candidate_matchers"])

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        found = _find(
            db_session,
            project,
            subject,
            [
                "Internationalization corridor forecast never matched",
                pattern,
            ],
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert [(row.id, matched) for row, matched in found] == [(match.id, pattern)]
    assert candidate_parameters
    if pattern.isascii() and re.search(r"[a-zA-Z0-9]{3}", pattern):
        assert all(re.fullmatch(r"%[a-zA-Z0-9]{3,32}%", value) for value in candidate_parameters)
    elif not pattern.isascii():
        assert f"%{pattern}%" in candidate_parameters


def test_main_signals_do_not_include_an_unmerged_branch(
    db_session: Session, project: Project
) -> None:
    subject = _entity(db_session, project, "place", "Harbour")
    public = _entity(db_session, project, "news_item", "Harbour public bulletin")
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Review")
    db_session.add(branch)
    db_session.commit()
    commit_boundary(db_session)
    with selected_branch_scope(branch.id):
        for index in range(41):
            _entity(db_session, project, "news_item", f"Harbour private draft {index}")
        db_session.commit()
        commit_boundary(db_session)
    found = signal_candidates(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        exclude_id=subject.id,
        timed_types=["news_item"],
        patterns=["Harbour"],
        since=datetime.now(timezone.utc) - timedelta(days=7),
    )
    assert [entity.id for entity, _ in found] == [public.id]


def _find(session, project, subject, patterns=None):
    return signal_candidates(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        exclude_id=subject.id,
        timed_types=["news_item"],
        patterns=patterns or ["Harbour"],
        since=datetime.now(timezone.utc) - timedelta(days=7),
    )


@pytest.mark.parametrize("pattern", [r"Harbour_%\Channel", "ÇANAKKALE"])
def test_canonical_matches_keep_case_literal_patterns_time_and_type(
    db_session: Session, project: Project, pattern: str
) -> None:
    now = datetime.now(timezone.utc)
    subject = _entity(db_session, project, "news_item", pattern)
    recent = _entity(db_session, project, "news_item", f"  Update: {pattern.lower()}  ")
    recent.valid_from = now - timedelta(days=1)
    old = _entity(db_session, project, "news_item", f"Old {pattern}")
    old.valid_from = now - timedelta(days=8)
    alias_only = _entity(db_session, project, "news_item", "Different district")
    alias_only.aliases = [pattern]
    wrong_type = _entity(db_session, project, "person", f"Resident at {pattern}")
    archived = _entity(db_session, project, "news_item", f"Archived {pattern}")
    archived.archived_at = now
    wildcard = _entity(db_session, project, "news_item", "HarbourAXChannel")
    db_session.add_all([recent, old, alias_only, wrong_type, archived, wildcard])
    db_session.commit()
    assert [
        (row.id, matched) for row, matched in _find(db_session, project, subject, [pattern])
    ] == [(recent.id, pattern)]


def test_search_terms_follow_rename_archive_and_restore(
    db_session: Session, project: Project
) -> None:
    subject = _entity(db_session, project, "place", "Harbour")
    news = _entity(db_session, project, "news_item", "Harbour bulletin")
    db_session.commit()
    assert [row.id for row, _ in _find(db_session, project, subject)] == [news.id]
    for name, archived, present in [
        ("Different district", None, False),
        ("Harbour renamed bulletin", None, True),
        ("Harbour renamed bulletin", datetime.now(timezone.utc), False),
        ("Harbour restored bulletin", None, True),
    ]:
        news.canonical_name, news.archived_at = name, archived
        db_session.add(news)
        db_session.commit()
        assert [row.id for row, _ in _find(db_session, project, subject)] == (
            [news.id] if present else []
        )


def test_selected_branch_replaces_main_before_matching(
    db_session: Session, project: Project
) -> None:
    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    subject = _entity(db_session, project, "place", "Harbour")
    original = _entity(db_session, project, "news_item", "Harbour original bulletin")
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Review")
    db_session.add(branch)
    db_session.commit()
    commit_boundary(db_session)
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, original, resource_kind="entity", display_name="Edited bulletin"
        )
        working.canonical_name = "Different district"
        db_session.add(working)
        db_session.commit()
        commit_boundary(db_session)
        assert _find(db_session, project, subject) == []
    assert [row.id for row, _ in _find(db_session, project, subject)] == [original.id]


def test_name_signal_window_is_newest_first_and_keeps_its_existing_cap(
    db_session: Session, project: Project
) -> None:
    subject = _entity(db_session, project, "place", "Harbour")
    now = datetime.now(timezone.utc)
    news = []
    for index in range(45):
        row = _entity(db_session, project, "news_item", f"Harbour bulletin {index}")
        row.valid_from = now - timedelta(minutes=index)
        db_session.add(row)
        news.append(row)
    db_session.commit()
    assert [row.id for row, _ in _find(db_session, project, subject)] == [
        row.id for row in news[:40]
    ]


def test_signal_query_does_not_scan_another_projects_matching_history(
    db_session: Session, project: Project
) -> None:
    import uuid

    from sqlalchemy import event, insert

    from backend.core.db.owner_operations import analyze_table
    from backend.models.knowledge.entities import Entity

    other = Project(name="Other signals", owner_id=project.owner_id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.flush()
    db_session.execute(
        insert(Entity),
        [
            dict(
                id=uuid.uuid4(),
                project_id=other.id,
                tenant_id=other.tenant_id,
                entity_type="news_item",
                canonical_name=f"Harbour bulletin {index}",
            )
            for index in range(12_000)
        ],
    )
    subject = _entity(db_session, project, "place", "Harbour")
    expected = _entity(db_session, project, "news_item", "Harbour local bulletin")
    db_session.commit()
    analyze_table(db_session, "entities")
    analyze_table(db_session, "entity_search_terms")
    queries = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if "ILIKE ANY" in statement:
            queries.append((statement, parameters))

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        found = _find(db_session, project, subject)
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert [row.id for row, _ in found] == [expected.id]
    assert len(queries) == 1
    plan = (
        db_session.connection()
        .exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + queries[0][0], queries[0][1])
        .scalar_one()[0]["Plan"]
    )

    def work(node):
        yield (
            node.get("Actual Rows", 0)
            + node.get("Rows Removed by Filter", 0)
            + node.get("Rows Removed by Index Recheck", 0)
        ) * node.get("Actual Loops", 1)
        for child in node.get("Plans", []):
            yield from work(child)

    assert max(work(plan)) < 1_000, plan


def test_equal_time_headlines_have_stable_order(db_session: Session, project: Project) -> None:
    subject = _entity(db_session, project, "place", "Harbour")
    when = datetime.now(timezone.utc) - timedelta(hours=1)
    items = []
    for index in range(45):
        row = _entity(db_session, project, "news_item", f"Harbour simultaneous bulletin {index}")
        row.valid_from = when
        db_session.add(row)
        items.append(row)
    db_session.commit()
    assert [row.id for row, _ in _find(db_session, project, subject)] == sorted(
        row.id for row in items
    )[:40]


def test_shared_search_keeps_every_subjects_own_exclusion_and_full_window(
    db_session: Session, project: Project
) -> None:
    from sqlalchemy import event

    from backend.modules.ontology.insights.signal_candidates import signal_candidates_batch

    when = datetime.now(timezone.utc) - timedelta(hours=1)
    entities = []
    for _ in range(50):
        entity = _entity(db_session, project, "news_item", "Harbour")
        entity.valid_from = when
        db_session.add(entity)
        entities.append(entity)
    db_session.commit()
    subjects = {entity.id: ["Harbour"] for entity in entities}
    args = dict(project_id=project.id, tenant_id=project.tenant_id)
    queries = []

    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        queries.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        result = signal_candidates_batch(
            db_session,
            **args,
            subjects=subjects,
            timed_types=["news_item"],
            since=when - timedelta(days=1),
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    ids = sorted(subjects)
    for subject, candidates in result.items():
        assert [row.id for row, _ in candidates] == [key for key in ids if key != subject][:40]
        assert all(matched == "Harbour" for _, matched in candidates)
    assert len(queries) == 2, queries


def test_prepared_shared_signals_equal_complete_individual_card_reads(
    db_session: Session, project: Project
) -> None:
    from sqlmodel import select

    from backend.models.knowledge.entity_brief_snapshots import EntityBriefSnapshot
    from backend.modules.ontology import create_type_definition
    from backend.modules.ontology.insights.brief_read import compute_entity_brief
    from backend.modules.permissions.disclosure import public_disclosure
    from backend.tests.integration.ontology.test_entity_brief_refresh import _run
    from backend.tests.integration.ontology.test_entity_brief_window import _edge

    definition = create_type_definition(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="news_item",
        display_name="News",
        properties=[{"name": "published_at", "type": "date", "temporal": False}],
        time_binding={"valid_from_property": "published_at"},
    )
    definition.summary_card = {"brief": {}}
    db_session.add(definition)
    entities = [_entity(db_session, project, "news_item", "Harbour") for _ in range(13)]
    when = datetime.now(timezone.utc) - timedelta(hours=1)
    for entity in entities:
        entity.valid_from = when
        db_session.add(entity)
    neighbour = _entity(db_session, project, "place", "Canal")
    for entity in entities[:2]:
        _edge(db_session, project, entity, neighbour, "near")
    db_session.commit()
    commit_boundary(db_session)
    result, _ = _run(db_session, project)
    assert result == {"prepared": 13, "total": 13, "complete": True}
    for snapshot in db_session.exec(select(EntityBriefSnapshot)):
        entity = db_session.get(type(entities[0]), snapshot.entity_id)
        from backend.core.middleware.tenant_context import tenant_scope

        with tenant_scope(project.tenant_id), public_disclosure():
            expected = compute_entity_brief(
                db_session,
                entity=entity,
                project=project,
                score_property=None,
                signal_days=7,
                now=snapshot.as_of,
                include_nearby=True,
            )
        assert snapshot.payload == expected
        assert snapshot.payload["signal_total"] == 12


def test_unique_searches_hydrate_their_matching_entities_together(
    db_session: Session, project: Project
) -> None:
    from sqlalchemy import event

    from backend.modules.ontology.insights.signal_candidates import signal_candidates_batch

    subjects = {}
    expected = {}
    for index in range(20):
        name = f"Topic {index:02d}"
        subject = _entity(db_session, project, "place", name)
        news = _entity(db_session, project, "news_item", name + " bulletin")
        subjects[subject.id] = [name]
        expected[subject.id] = news.id
    db_session.commit()
    args = dict(project_id=project.id, tenant_id=project.tenant_id)
    queries = []

    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        queries.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        found = signal_candidates_batch(
            db_session,
            **args,
            subjects=subjects,
            timed_types=["news_item"],
            since=datetime.now(timezone.utc) - timedelta(days=7),
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert {key: [row.id for row, _ in rows] for key, rows in found.items()} == {
        key: [value] for key, value in expected.items()
    }
    assert len(queries) == 21, queries


@pytest.mark.parametrize("pattern,canonical", [("İSTANBUL", "istanbul"), ("ΚΟΣΜΟΣ", "κοσμοσ")])
def test_index_candidates_use_database_case_matching_for_single_and_shared_reads(
    db_session: Session, project: Project, pattern: str, canonical: str
) -> None:
    from backend.modules.ontology.insights.signal_candidates import signal_candidates_batch

    subject = _entity(db_session, project, "place", pattern)
    other_subject = _entity(db_session, project, "place", f"Other {pattern}")
    expected = _entity(db_session, project, "news_item", f"Update: {canonical}")
    db_session.commit()
    patterns = ["Unrelated place", pattern]
    individual = _find(db_session, project, subject, patterns)
    shared = signal_candidates_batch(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        subjects={subject.id: patterns, other_subject.id: patterns},
        timed_types=["news_item"],
        since=datetime.now(timezone.utc) - timedelta(days=7),
    )
    assert [(row.id, matched) for row, matched in individual] == [(expected.id, pattern)]
    assert shared == {subject.id: individual, other_subject.id: individual}
