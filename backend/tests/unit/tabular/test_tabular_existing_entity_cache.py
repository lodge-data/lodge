from sqlalchemy.orm import object_session
from sqlmodel import Session, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.materialization import existing_entities
from backend.modules.ontology.tabular_mapping.materialization.existing_entities import (
    ExistingEntityCache,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    ExistingRelationshipCache,
)


def test_existing_entity_cache_releases_flushed_windows(
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Player {index}",
            properties={"payload": "x" * 100_000},
        )
        for index in range(3)
    ]
    db_session.add_all(entities)
    db_session.commit()
    entity_ids = [entity.id for entity in entities]
    project_id = project.id
    tenant_id = project.tenant_id
    db_session.expunge_all()
    cache = ExistingEntityCache(
        db_session,
        project_id=project_id,
        tenant_id=tenant_id,
        release_windows=True,
    )

    cache.prefetch(entity_ids)

    assert cache.cached_count == 3
    loaded = cache.get(entity_ids[0])
    assert loaded is not None
    loaded.canonical_name = "Updated player"

    cache.release_window()

    assert cache.cached_count == 0
    assert object_session(loaded) is None
    assert db_session.scalar(select(Entity.canonical_name).where(Entity.id == entity_ids[0])) == (
        "Updated player"
    )


def test_existing_entity_cache_releases_merged_members_with_windows(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    archived = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Merged archived",
        archived_at=utcnow(),
    )
    db_session.add(archived)
    project_id = project.id
    tenant_id = project.tenant_id
    db_session.commit()
    entity_id = archived.id
    db_session.expunge_all()
    monkeypatch.setattr(
        existing_entities,
        "resolution_merged_member_ids",
        lambda *_args, **_kwargs: {entity_id},
    )
    cache = ExistingEntityCache(
        db_session,
        project_id=project_id,
        tenant_id=tenant_id,
        release_windows=True,
    )

    cache.prefetch([entity_id])
    assert cache.resolution_merged(entity_id)
    cache.release_window()

    assert cache.cached_count == 0
    assert not cache.resolution_merged(entity_id)


def test_existing_entity_cache_keeps_run_created_endpoints_pinned(
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Pinned team",
    )
    cache = ExistingEntityCache(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        release_windows=True,
    )

    cache.pin(entity)
    cache.release_window()

    assert cache.get(entity.id) is entity
    assert cache.cached_count == 1


def test_existing_relationship_cache_prefetches_and_releases_windows(
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Player",
    )
    targets = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="team",
            canonical_name=f"Team {index}",
        )
        for index in range(2)
    ]
    db_session.add_all([source, *targets])
    db_session.flush()
    relationships = [
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="plays_for",
            properties={"season": "2025"},
        )
        for target in targets
    ]
    db_session.add_all(relationships)
    db_session.commit()
    keys = {
        (relationship.from_entity_id, relationship.to_entity_id, relationship.relationship_type)
        for relationship in relationships
    }
    missing_key = (source.id, source.id, "plays_for")
    project_id = project.id
    tenant_id = project.tenant_id
    db_session.expunge_all()
    cache = ExistingRelationshipCache(
        db_session,
        project_id=project_id,
        tenant_id=tenant_id,
        release_windows=True,
    )

    cache.prefetch([*keys, missing_key])

    assert set(cache) == keys
    assert cache.known_absent(missing_key)
    loaded = next(iter(cache.values()))
    assert isinstance(loaded, EntityRelationship)
    loaded.properties = {"season": "2026"}

    cache.release_window()

    assert cache == {}
    assert not cache.known_absent(missing_key)
    assert object_session(loaded) is None
    assert db_session.scalar(
        select(EntityRelationship.properties).where(EntityRelationship.id == loaded.id)
    ) == {"season": "2026"}


def test_existing_entity_cache_reprefetches_branch_copies_after_release(
    db_session: Session,
    project: Project,
) -> None:
    """A released window's branch-copied entity must come back on re-prefetch.

    Once ensure_branch_entity replaces a Main row inside a branch, the ambient
    branch scope hides the Main row and the working copy has a different id -
    a plain re-select by the ORIGINAL id returns nothing, the cache misses,
    and a miss creates a second entity for a row that already has one. The
    prefetch resolves replaced originals through ProjectBranchChange first.
    """

    from backend.core.ontology.branch_scope import project_branch_scope
    from backend.models.base import utcnow
    from backend.models.project_branches import ProjectBranch

    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Branch window player",
    )
    db_session.add(entity)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Window re-prefetch branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    original_id = entity.id
    branch_id = branch.id
    project_id = project.id
    tenant_id = project.tenant_id
    db_session.expunge_all()

    with project_branch_scope(branch_id):
        cache = ExistingEntityCache(
            db_session,
            project_id=project_id,
            tenant_id=tenant_id,
            release_windows=True,
        )
        cache.prefetch([original_id])
        first = cache.get(original_id)
        assert first is not None
        assert first.project_branch_id == branch_id
        working_id = first.id
        assert working_id != original_id

        cache.release_window()
        assert cache.cached_count == 0

        cache.prefetch([original_id])
        second = cache.get(original_id)
        assert second is not None, (
            "released branch working copy vanished on re-prefetch; "
            "the row loop would create a duplicate entity"
        )
        assert second.id == working_id
        assert second.project_branch_id == branch_id
