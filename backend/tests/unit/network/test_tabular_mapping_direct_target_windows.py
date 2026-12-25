from datetime import timedelta

from sqlalchemy import event
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import (
    targets,
)
from backend.modules.ontology.tabular_mapping.materialization.direct_target_window import (
    DirectTargetWindow,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    row_relationship_targets,
)
from backend.modules.ontology.tabular_mapping.materialization.row_prefetch import (
    prefetch_direct_target_windows,
    release_direct_target_windows,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.targets import (
    _prepare_relationship_target_resolvers,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


def test_large_direct_targets_are_resolved_once_per_write_window_without_a_source_scan(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    target_table, target_mapping = source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
    )
    target_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Spill target",
    )
    db_session.add(target_entity)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=target_table.id,
        mapping_id=target_mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    identity = {"doi": "10.7300/spilled"}
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=target_table.id,
            mapping_id=target_mapping.id,
            materialization_run_id=run.id,
            entity_id=target_entity.id,
            row_key=_row_key(target_table.id, identity),
            identity_values=identity,
        )
    )
    db_session.flush()
    relationship = {
        "relationship_type": "published_as",
        "source_columns": ["publication_doi"],
        "target_identity_columns": ["doi"],
        "target_mapping_id": str(target_mapping.id),
    }
    rows = [
        {"wide": "x" * 10_000, "publication_doi": "10.7300/spilled"},
        {"wide": "y" * 10_000, "publication_doi": "missing"},
    ]

    def fail_full_scan():
        raise AssertionError("target prepass decoded full source rows")
        yield

    monkeypatch.setattr(targets, "DIRECT_TARGET_PRELOAD_BYTE_BUDGET", 0)
    resolved = _prepare_relationship_target_resolvers(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        validation=MappingValidation(
            entity_type="fact",
            identity_columns=["id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[relationship, {**relationship, "relationship_type": "cites"}],
        ),
        rows=RowSource(
            count=len(rows),
            factory=fail_full_scan,
            columns_factory=lambda _columns: (_ for _ in ()).throw(
                AssertionError("direct targets triggered a planning scan")
            ),
        ),
    )
    statements: list[str] = []

    def capture_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture_statement)
    target_windows = []
    try:
        target_windows = prefetch_direct_target_windows(
            rows,
            resolved_relationship_mappings=resolved,
        )
        assert all(item.target_entities_by_row_key == {} for item in resolved)
        assert len(target_windows) == 1
        assert len(target_windows[0]) == 1
        first = row_relationship_targets(resolved[0], row=rows[0], row_index=0)
        assert first[0][0] == identity
        assert first[0][1] is not None
        assert first[0][1].id == target_entity.id
    finally:
        event.remove(bind, "before_cursor_execute", capture_statement)
        release_direct_target_windows(target_windows)
    target_selects = [
        statement for statement in statements if "requested as materialized" in statement.lower()
    ]
    if db_session.get_bind().dialect.name == "postgresql":
        assert len(target_selects) == 1
        assert "join lateral" in target_selects[0].lower()
        assert "distinct on" not in target_selects[0].lower()
    else:
        # The portable path uses SQLModel's tuple lookup and does not emit the
        # PostgreSQL-only set-based statement captured above.
        assert target_selects == []
    assert not any("TEMP" in statement.upper() for statement in statements)
    assert not any("CREATE " in statement.upper() for statement in statements)
    assert not any("DROP " in statement.upper() for statement in statements)


def test_direct_target_preload_budget_is_global_across_target_mappings(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    _, first_mapping = source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    _, second_mapping = source_mapping(
        db_session, project, entity_type="conference", identity_columns=["id"]
    )
    budget = 10_000
    retained = 4_000
    seen_budgets: list[int] = []

    def load_bounded(_session, *, byte_budget, **_kwargs):
        seen_budgets.append(byte_budget)
        return {f"row-{len(seen_budgets)}": object()}

    monkeypatch.setattr(targets, "DIRECT_TARGET_PRELOAD_BYTE_BUDGET", budget)
    monkeypatch.setattr(targets, "_load_bounded_relationship_target_entities", load_bounded)
    monkeypatch.setattr(targets, "_estimated_target_cache_bytes", lambda _targets: retained)
    monkeypatch.setattr(targets, "_bounded_target_identity_index", lambda *_args, **_kwargs: {})

    _prepare_relationship_target_resolvers(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        validation=MappingValidation(
            entity_type="game",
            identity_columns=["id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[
                {
                    "relationship_type": "at_venue",
                    "source_columns": ["venue_id"],
                    "target_identity_columns": ["id"],
                    "target_mapping_id": str(first_mapping.id),
                },
                {
                    "relationship_type": "in_conference",
                    "source_columns": ["conference_id"],
                    "target_identity_columns": ["id"],
                    "target_mapping_id": str(second_mapping.id),
                },
            ],
        ),
        rows=RowSource.from_list([{"id": "g1"}]),
    )

    assert seen_budgets == [budget, budget - retained]


def test_direct_target_window_resolves_the_visible_branch_entity(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
    )
    main_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Main publication",
    )
    db_session.add(main_entity)
    db_session.flush()
    main_run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="main",
        status="completed",
    )
    db_session.add(main_run)
    db_session.flush()
    identity = {"doi": "10.7300/branch-visible"}
    row_key = _row_key(table.id, identity)
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=main_run.id,
            entity_id=main_entity.id,
            row_key=row_key,
            identity_values=identity,
            updated_at=utcnow() - timedelta(minutes=5),
        )
    )
    wrong_type_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="venue",
        canonical_name="Wrong type",
    )
    db_session.add(wrong_type_entity)
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=main_run.id,
            entity_id=wrong_type_entity.id,
            row_key=row_key,
            identity_values=identity,
            updated_at=utcnow(),
        )
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Target resolver branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    with selected_branch_scope(branch.id):
        working_entity = ensure_branch_entity(db_session, main_entity)
        working_entity.canonical_name = "Branch publication"
        db_session.add(working_entity)
        db_session.flush()
        window = DirectTargetWindow(
            db_session,
            target_mapping=mapping,
            tenant_id=project.tenant_id,
            project_id=project.id,
            target_identity_columns=["doi"],
        )
        window.prefetch({(identity["doi"],)})
        resolved = window.get((identity["doi"],))
        assert resolved is not None
        assert resolved.id == working_entity.id
        window.release_window()

    main_window = DirectTargetWindow(
        db_session,
        target_mapping=mapping,
        tenant_id=project.tenant_id,
        project_id=project.id,
        target_identity_columns=["doi"],
    )
    main_window.prefetch({(identity["doi"],)})
    resolved_main = main_window.get((identity["doi"],))
    assert resolved_main is not None
    assert resolved_main.id == main_entity.id
