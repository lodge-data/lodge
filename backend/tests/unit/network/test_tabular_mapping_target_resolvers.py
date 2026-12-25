import uuid
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import existing_contributions
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
    ExistingContributionRef,
    lookup_existing_contributions,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    row_relationship_targets,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    _load_relationship_target_entities,
)
from backend.modules.ontology.tabular_mapping.materialization.targets import (
    _prepare_relationship_target_resolvers,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


def test_existing_contribution_lookup_compiles_scoped_deterministic_latest_query(
    monkeypatch,
) -> None:
    class CaptureSession:
        statement = None

        def execute(self, statement):
            self.statement = statement
            return SimpleNamespace(partitions=lambda _size: iter(()))

    session = CaptureSession()
    branch_id = uuid.uuid4()
    monkeypatch.setattr(existing_contributions, "current_project_branch_id", lambda: branch_id)

    lookup_existing_contributions(
        session,  # type: ignore[arg-type]
        datatable_id=uuid.uuid4(),
        entity_types={"publication"},
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
    )

    assert session.statement is not None
    sql = str(session.statement.compile(dialect=postgresql.dialect()))
    assert "entity_tabular_contributions.project_id" in sql
    assert "entity_tabular_contributions.project_branch_id" in sql
    assert "entity_tabular_contributions.id DESC" in sql


def test_existing_contribution_lookup_returns_lightweight_references(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Memory-safe publication",
    )
    db_session.add(entity)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    contribution = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=entity.id,
        row_key="memory-safe-row",
        identity_values={"doi": "10.7300/lodge-memory.1"},
        source_columns={"large_payload": "x" * 100_000},
    )
    db_session.add(contribution)
    db_session.flush()
    entity_id = entity.id
    db_session.expunge_all()

    existing = lookup_existing_contributions(
        db_session,
        datatable_id=table.id,
        entity_types={"publication"},
        tenant_id=project.tenant_id,
    )

    assert existing == {
        "memory-safe-row": ExistingContributionRef(
            row_key="memory-safe-row",
            entity_id=entity_id,
            id=contribution.id,
            mapping_id=mapping.id,
            project_branch_id=contribution.project_branch_id,
        )
    }
    assert not any(
        isinstance(value, EntityTabularContribution) for value in db_session.identity_map.values()
    )


def test_existing_contribution_lookup_selects_only_latest_matching_entity(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
    )
    older = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Older publication",
    )
    newer = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Newer publication",
    )
    db_session.add_all([older, newer])
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    row_key = "latest-row"
    now = utcnow()
    contributions = [
        EntityTabularContribution(
            id=uuid.UUID(int=1),
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=older.id,
            row_key=row_key,
            identity_values={},
            updated_at=now,
        ),
        EntityTabularContribution(
            id=uuid.UUID(int=2),
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=newer.id,
            row_key=row_key,
            identity_values={},
            updated_at=now,
        ),
    ]
    db_session.add_all(contributions)
    db_session.flush()

    existing = lookup_existing_contributions(
        db_session,
        datatable_id=table.id,
        entity_types={"publication"},
        tenant_id=project.tenant_id,
    )

    assert existing == {
        row_key: ExistingContributionRef(
            row_key=row_key,
            entity_id=newer.id,
            id=contributions[1].id,
            mapping_id=mapping.id,
            project_branch_id=contributions[1].project_branch_id,
        )
    }


def test_existing_contribution_cache_releases_each_write_window(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
    )
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name=f"Publication {index}",
        )
        for index in range(3)
    ]
    db_session.add_all(entities)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    keys = [f"row-{index}" for index in range(3)]
    db_session.add_all(
        [
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                row_key=row_key,
                identity_values={},
            )
            for entity, row_key in zip(entities, keys, strict=True)
        ]
    )
    db_session.flush()
    cache = ExistingContributionCache(
        db_session,
        datatable_id=table.id,
        entity_types={"publication"},
        tenant_id=project.tenant_id,
        release_windows=True,
    )

    cache.prefetch(keys[:2])
    assert set(cache) == set(keys[:2])
    cache.release_window()
    assert cache == {}

    cache.prefetch(keys[2:])
    assert set(cache) == {keys[2]}
    assert list(cache.iter_prior_keys()) == sorted(keys)
    cache.release_window()
    assert cache == {}


def test_load_relationship_target_entities_uses_latest_contribution(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
    )
    older_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Older publication",
    )
    newer_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Newer publication",
    )
    wrong_mapping_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Wrong mapping publication",
    )
    wrong_mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=2,
        status="active",
        name="Overlapping publication mapping",
        schema_fingerprint="overlapping-schema",
        mapping_config=dict(mapping.mapping_config),
    )
    db_session.add_all([older_entity, newer_entity, wrong_mapping_entity, wrong_mapping])
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    wrong_mapping_run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=wrong_mapping.id,
        schema_fingerprint="overlapping-schema",
        status="completed",
    )
    db_session.add(wrong_mapping_run)
    db_session.flush()
    run_id = run.id
    row_key = _row_key(table.id, {"doi": "10.7300/lodge-stress.1"})
    now = utcnow()
    db_session.add_all(
        [
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run_id,
                entity_id=older_entity.id,
                row_key=row_key,
                identity_values={"doi": "10.7300/lodge-stress.1"},
                updated_at=now - timedelta(minutes=5),
            ),
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run_id,
                entity_id=newer_entity.id,
                row_key=row_key,
                identity_values={"doi": "10.7300/lodge-stress.1"},
                updated_at=now,
            ),
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=wrong_mapping.id,
                materialization_run_id=wrong_mapping_run.id,
                entity_id=wrong_mapping_entity.id,
                row_key=row_key,
                identity_values={"doi": "10.7300/lodge-stress.1"},
                updated_at=now + timedelta(minutes=5),
            ),
        ]
    )
    db_session.flush()

    resolved = _load_relationship_target_entities(
        db_session,
        target_mapping=mapping,
        target_row_keys={row_key, "missing"},
        tenant_id=project.tenant_id,
        project_id=project.id,
    )

    assert set(resolved) == {row_key}
    assert resolved[row_key].id == newer_entity.id

    cross_tenant = _load_relationship_target_entities(
        db_session,
        target_mapping=mapping,
        target_row_keys={row_key},
        tenant_id=uuid.uuid4(),
        project_id=project.id,
    )
    assert cross_tenant == {}

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Target fallback branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        inherited = _load_relationship_target_entities(
            db_session,
            target_mapping=mapping,
            target_row_keys={row_key},
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
    assert inherited[row_key].id == newer_entity.id

    with project_branch_scope(branch.id):
        archived_branch_entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="publication",
            canonical_name="Archived branch publication",
            archived_at=utcnow(),
        )
        db_session.add(archived_branch_entity)
        db_session.flush()
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run_id,
                entity_id=archived_branch_entity.id,
                row_key=row_key,
                identity_values={"doi": "10.7300/lodge-stress.1"},
                updated_at=now + timedelta(minutes=10),
            )
        )
        db_session.commit()
    with project_branch_scope(branch.id):
        branch_archived_fallback = _load_relationship_target_entities(
            db_session,
            target_mapping=mapping,
            target_row_keys={row_key},
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
    assert branch_archived_fallback[row_key].id == newer_entity.id

    newer_entity.archived_at = utcnow()
    db_session.add(newer_entity)
    db_session.commit()
    with project_branch_scope(branch.id):
        fallback = _load_relationship_target_entities(
            db_session,
            target_mapping=mapping,
            target_row_keys={row_key},
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
    assert fallback[row_key].id == older_entity.id

    older_entity.archived_at = utcnow()
    db_session.add(older_entity)
    db_session.commit()
    with project_branch_scope(branch.id):
        missing = _load_relationship_target_entities(
            db_session,
            target_mapping=mapping,
            target_row_keys={row_key},
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
    assert missing == {}


def test_prepare_relationship_target_resolvers_caches_source_row_targets(
    db_session: Session,
    project: Project,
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
        canonical_name="Cached target",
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
    target_identity = {"doi": "10.7300/lodge-stress.2"}
    target_row_key = _row_key(target_table.id, target_identity)
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=target_table.id,
            mapping_id=target_mapping.id,
            materialization_run_id=run.id,
            entity_id=target_entity.id,
            row_key=target_row_key,
            identity_values=target_identity,
        )
    )
    db_session.flush()

    relationship = {
        "relationship_type": "fact_publication",
        "source_columns": ["publication_doi"],
        "target_identity_columns": ["doi"],
        "target_mapping_id": str(target_mapping.id),
    }
    alternate_relationship = {
        **relationship,
        "relationship_type": "fact_alternate_publication",
        "source_columns": ["alternate_publication_doi"],
    }
    source_iterations = 0

    def source_rows():
        nonlocal source_iterations
        source_iterations += 1
        yield from [
            {"fact_id": "fact-1", "publication_doi": ""},
            {"fact_id": "fact-2", "publication_doi": "10.7300/lodge-stress.2"},
            {"fact_id": "fact-3", "publication_doi": "missing"},
        ]

    resolved = _prepare_relationship_target_resolvers(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        validation=MappingValidation(
            entity_type="authorship_fact",
            identity_columns=["fact_id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[relationship, alternate_relationship],
        ),
        rows=RowSource(count=3, factory=source_rows),
    )

    assert len(resolved) == 2
    assert source_iterations == 0
    resolver = resolved[0]
    assert resolver.target_entities_by_row_key is resolved[1].target_entities_by_row_key
    assert resolver.target_entities_by_row_key[target_row_key].id == target_entity.id

    row_targets = [
        row_relationship_targets(resolver, row=row, row_index=row_index)
        for row_index, row in enumerate(
            [
                {"fact_id": "fact-1", "publication_doi": ""},
                {"fact_id": "fact-2", "publication_doi": "10.7300/lodge-stress.2"},
                {"fact_id": "fact-3", "publication_doi": "missing"},
            ]
        )
    ]
    assert row_targets[0] == [({"doi": ""}, None)]
    assert row_targets[1][0][0] == target_identity
    resolved_target = row_targets[1][0][1]
    assert resolved_target is not None
    assert resolved_target.id == target_entity.id
    assert resolved_target.project_id == project.id
    assert resolved_target.tenant_id == project.tenant_id
    assert row_targets[2] == [({"doi": "missing"}, None)]
