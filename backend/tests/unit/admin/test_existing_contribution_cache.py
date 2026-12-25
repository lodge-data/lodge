import uuid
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
from backend.modules.ontology.tabular_mapping.materialization import (
    existing_contributions,
    existing_state,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    KIND_ENTITY_KEY,
    RunScratch,
)
from backend.modules.ontology.tabular_mapping.replacement import ReplacedChain
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


def test_prior_key_query_scopes_before_streaming_and_closes(monkeypatch) -> None:
    monkeypatch.setattr(existing_contributions, "_PRIOR_KEY_PAGE_SIZE", 2)

    class Result:
        closed = False
        def scalars(self):
            return self
        def partitions(self, size):
            yield ["candidate-a", "candidate-b"]
        def close(self):
            self.closed = True

    class CaptureSession:
        result = Result()
        calls = 0
        def execute(self, statement):
            assert progress  # Cancellation/phase notification precedes the first SQL.
            self.calls += 1
            if self.calls % 2:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(
                    all=lambda: ["candidate-a", "candidate-b"] if self.calls == 1 else []
                ))
            self.statement = statement
            return self.result

    session = CaptureSession()
    progress = []
    cache = ExistingContributionCache(
        session,  # type: ignore[arg-type]
        datatable_id=uuid.uuid4(), entity_types={"publication"},
        tenant_id=uuid.uuid4(), project_id=uuid.uuid4(), release_windows=True,
        scratch_run_id=uuid.uuid4(), scratch_generation=uuid.uuid4(),
        progress_callback=lambda stage, processed, total: progress.append(
            (stage, processed, total)
        ),
    )
    assert list(cache.iter_prior_keys()) == ["candidate-a", "candidate-b"]
    assert session.result.closed
    assert progress == [("stale_entity_key_candidates", 0, None),
                        ("stale_entity_key_candidates", 2, None)]
    sql = str(session.statement.compile(dialect=postgresql.dialect()))
    assert "unseen_prior_keys AS MATERIALIZED" in sql
    assert "OFFSET" in sql
    assert "entities.entity_type IN" in sql
    assert "entity_tabular_contributions.project_id" in sql
    assert "tabular_materialization_run_entities" in sql
    assert "tabular_materialization_run_keys" in sql
    session.calls = 0
    stream = cache.iter_prior_keys()
    assert next(stream) == "candidate-a"
    session.result.closed = False
    stream.close()
    assert session.result.closed
    def cancel(stage, count, total):
        raise RuntimeError("cancelled before SQL")
    cache._progress_callback = cancel
    session.calls = 0
    import pytest
    with pytest.raises(RuntimeError, match="cancelled before SQL"):
        list(cache.iter_prior_keys())
    assert session.calls == 0


def test_prior_keys_are_paged_scoped_and_subtract_run_protected_keys(
    db_session: Session,
    monkeypatch,
    project: Project,
) -> None:
    monkeypatch.setattr(existing_contributions, "_PRIOR_KEY_PAGE_SIZE", 1)
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
    )
    valid_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Prior publication",
    )
    wrong_type_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Wrong type",
    )
    wrong_tenant = uuid.uuid4()
    wrong_tenant_entity = Entity(
        tenant_id=wrong_tenant,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Wrong tenant",
    )
    db_session.add_all([valid_entity, wrong_type_entity, wrong_tenant_entity])
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="running",
    )
    db_session.add(run)
    db_session.flush()

    def add_contribution(
        row_key: str,
        entity_id: uuid.UUID,
        *,
        tenant_id: uuid.UUID = project.tenant_id,
        project_branch_id: uuid.UUID | None = None,
    ) -> None:
        db_session.add(
            EntityTabularContribution(
                tenant_id=tenant_id,
                project_id=project.id,
                project_branch_id=project_branch_id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity_id,
                row_key=row_key,
            )
        )

    add_contribution("stale-row", valid_entity.id)
    add_contribution("stale-row-2", valid_entity.id)
    add_contribution("active-row", valid_entity.id)
    add_contribution("failed-row", valid_entity.id)
    add_contribution("wrong-type-row", wrong_type_entity.id)
    add_contribution("wrong-tenant-row", wrong_tenant_entity.id, tenant_id=wrong_tenant)

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Prior-key branch",
        clock_at=utcnow(),
    )
    sibling = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Prior-key sibling",
        clock_at=utcnow(),
    )
    db_session.add_all([branch, sibling])
    db_session.flush()
    branch_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="publication",
        canonical_name="Branch publication",
    )
    sibling_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=sibling.id,
        entity_type="publication",
        canonical_name="Sibling publication",
    )
    with project_branch_scope(branch.id):
        db_session.add(branch_entity)
        db_session.flush()
        add_contribution("branch-row", branch_entity.id, project_branch_id=branch.id)
        db_session.flush()
    with project_branch_scope(sibling.id):
        db_session.add(sibling_entity)
        db_session.flush()
        add_contribution("sibling-row", sibling_entity.id, project_branch_id=sibling.id)
        db_session.flush()

    scratch = RunScratch(
        db_session,
        run_id=run.id,
        generation=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    scratch.write_entities(
        [
            {
                "ordinal": 0,
                "row_key": "active-row",
                "entity_id": valid_entity.id,
                "contribution_id": uuid.uuid4(),
                "is_new": False,
                "compiled_existing": True,
                "changed": False,
                "property_purged": False,
            }
        ]
    )
    scratch.write_keys(KIND_ENTITY_KEY, {"failed-row": False})
    progress = []
    cache = ExistingContributionCache(
        db_session,
        datatable_id=table.id,
        entity_types={"publication"},
        tenant_id=project.tenant_id,
        project_id=project.id,
        release_windows=True,
        scratch_run_id=scratch.run_id,
        scratch_generation=scratch.generation,
        progress_callback=lambda stage, count, total: progress.append(count),
    )

    assert list(cache.iter_prior_keys()) == ["stale-row", "stale-row-2"]
    assert progress[0] == 0 and progress[-1] > 2  # Every checked page advances progress.
    progress.clear()
    with project_branch_scope(branch.id):
        assert list(cache.iter_prior_keys()) == ["branch-row", "stale-row", "stale-row-2"]
        assert progress[0] == 0 and progress[-1] > 3
    scratch.write_keys(KIND_ENTITY_KEY, {
        "stale-row": False, "stale-row-2": False, "branch-row": False,
    })
    progress.clear()
    with project_branch_scope(branch.id):
        assert list(cache.iter_prior_keys()) == []
    assert progress[0] == 0 and progress[-1] > 3
    assert progress == sorted(set(progress))


def test_prior_key_scope_requires_matching_null_entity_tenant(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
    )
    null_tenant_entity = Entity(
        tenant_id=None,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Legacy tenant publication",
    )
    mismatched_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Mismatched tenant publication",
    )
    db_session.add_all([null_tenant_entity, mismatched_entity])
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=None,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    for row_key, entity_id in (
        ("null-tenant-row", null_tenant_entity.id),
        ("mismatched-tenant-row", mismatched_entity.id),
    ):
        db_session.add(
            EntityTabularContribution(
                tenant_id=None,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity_id,
                row_key=row_key,
            )
        )
    db_session.flush()

    cache = ExistingContributionCache(
        db_session,
        datatable_id=table.id,
        entity_types={"publication"},
        tenant_id=None,
        project_id=project.id,
        release_windows=True,
    )

    assert list(cache.iter_prior_keys()) == ["null-tenant-row"]


def test_resume_scratch_generation_is_threaded_into_prior_key_cache(monkeypatch) -> None:
    captured: dict[str, object] = {}
    original_cache = existing_state.ExistingContributionCache

    class CapturingCache(original_cache):
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(existing_state, "ExistingContributionCache", CapturingCache)
    monkeypatch.setattr(
        existing_state, "datatable_has_prior_tabular_outputs", lambda *_, **__: False
    )
    monkeypatch.setattr(existing_state, "lookup_existing_contributions", lambda *_, **__: {})
    monkeypatch.setattr(existing_state, "_has_reusable_archived_entities", lambda *_, **__: False)
    monkeypatch.setattr(existing_state, "_load_reusable_archived_entities", lambda *_, **__: {})
    monkeypatch.setattr(existing_state, "unresolved_target_entity_types", lambda _: set())
    monkeypatch.setattr(existing_state, "current_project_branch_id", lambda: None)
    monkeypatch.setattr(
        existing_state,
        "replaced_chain",
        lambda *_: ReplacedChain(mapping_ids=(), datatable_ids=()),
    )

    run_id = uuid.uuid4()
    generation = uuid.uuid4()
    project_id = uuid.uuid4()
    timings: dict[str, float] = {}
    existing_state.load_existing_materialization_state(
        SimpleNamespace(),
        mapping=SimpleNamespace(project_id=project_id),
        datatable=SimpleNamespace(id=uuid.uuid4(), project_id=project_id),
        tenant_id=uuid.uuid4(),
        validation=existing_state.MappingValidation(
            entity_type="publication",
            identity_columns=["doi"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[],
        ),
        rows=SimpleNamespace(count=1),
        relationship_projection_enabled=False,
        resolved_relationship_mappings=[],
        stage_timings_sec=timings,
        skip_legacy_output_hydration=True,
        restart_scratch=SimpleNamespace(run_id=run_id, generation=generation),
    )

    assert captured["stage_timings_sec"] is timings
    assert captured["scratch_run_id"] == run_id
    assert captured["scratch_generation"] == generation


def test_prior_keys_follow_actual_entities_across_retired_mapping_and_source(
    db_session: Session, project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session, project, entity_type="publication", identity_columns=["doi"]
    )
    other_table, _ = source_mapping(
        db_session, project, entity_type="person", identity_columns=["name"]
    )
    predecessor = TabularOntologyMapping(
        tenant_id=project.tenant_id, project_id=project.id, datatable_id=table.id,
        version=0, status="retired", name="Prior mapping", schema_fingerprint="prior",
        mapping_config={"entity_type": "former_type"},
    )
    entity = Entity(
        tenant_id=project.tenant_id, project_id=project.id, entity_type="publication",
        canonical_name="Shared archived placeholder", source_asset_kind="datatable",
        source_asset_id=other_table.id, archived_at=utcnow(),
        properties={"_tabular": {"unresolved_target": True}},
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id, project_id=project.id, datatable_id=table.id,
        mapping_id=mapping.id, schema_fingerprint="test", status="completed",
    )
    db_session.add_all([predecessor, entity, run])
    db_session.flush()
    for source, owner, key in (
        (table.id, predecessor.id, "prior-key"),
        (table.id, mapping.id, "prior-key"),
        (other_table.id, predecessor.id, "other-source-key"),
    ):
        db_session.add(EntityTabularContribution(
            tenant_id=project.tenant_id, project_id=project.id, datatable_id=source,
            mapping_id=owner, entity_id=entity.id, row_key=key, materialization_run_id=run.id,
        ))
    db_session.flush()
    cache = ExistingContributionCache(
        db_session, datatable_id=table.id, entity_types={"publication"},
        tenant_id=project.tenant_id, project_id=project.id, release_windows=True,
    )
    assert list(cache.iter_prior_keys()) == ["prior-key"]
    cache._entity_types = {"former_type"}
    assert list(cache.iter_prior_keys()) == []
