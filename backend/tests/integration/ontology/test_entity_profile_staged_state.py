"""Bounded profile state staging preserves full output and avoids global reads."""

import uuid

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.native_bulk import materialize_profiles_set_based
from backend.modules.ontology.entity_profiles.native_staging import (
    stage_profile_sources,
    stage_profile_state,
)
from backend.modules.ontology.entity_profiles.service import materialize_entity_profiles_for_ids
from backend.tests.integration.ontology.test_entity_profile_native_idempotency import (
    _install_native_profile_migration_helpers,  # noqa: F401
    _profile_state,
)


def test_high_fanout_matches_python_and_native_plan_reads_only_staged_state(db_session, project):
    entities = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="account",
            canonical_name=f"Account {index}",
            properties={"score": index},
            aliases=[],
            mention_count=1,
        )
        for index in range(16)
    ]
    db_session.add_all(entities)
    db_session.flush()
    ids = [entity.id for entity in entities]
    for entity in entities:
        db_session.add_all(
            [
                OntologyPropertyProvenance(
                    entity_id=entity.id,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    property_name="score",
                    value_fingerprint=str(index % 2),
                    value_type="number",
                    source_kind="datatable",
                    source_id=uuid.uuid4(),
                    status="active",
                )
                for index in range(256)
            ]
        )
    db_session.commit()
    plans = []

    def capture(conn, _cursor, statement, parameters, _context, _many):
        if statement.lstrip().startswith("WITH requested AS"):
            plans.append(
                conn.exec_driver_sql("EXPLAIN (FORMAT JSON) " + statement, parameters).scalar()
            )

    event.listen(db_session.get_bind(), "before_cursor_execute", capture)
    try:
        result = materialize_profiles_set_based(db_session, ids)
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", capture)
    db_session.commit()
    assert result.profiles_materialized == len(ids)
    assert len(plans) == 1

    def reads(node):
        yield node
        for child in node.get("Plans", []):
            yield from reads(child)

    nodes = list(reads(plans[0][0]["Plan"]))
    assert not any(
        node.get("Relation Name") in {"entities", "entity_profiles"} and "Scan" in node["Node Type"]
        for node in nodes
    )
    assert any(node.get("Relation Name") == "profile_entities" for node in nodes)
    assert any(node.get("Relation Name") == "profile_existing" for node in nodes)
    native = {}
    for profile in db_session.exec(select(EntityProfile).where(EntityProfile.entity_id.in_(ids))):
        native[profile.entity_id] = _profile_state(profile)
        assert profile.source_counts["property_provenance"] == 256
        profile.source_fingerprint = "force-independent-python-rebuild"
        profile.freshness_status = "stale"
        db_session.add(profile)
    db_session.commit()
    python = materialize_entity_profiles_for_ids(
        db_session,
        ids,
        generate_llm_summaries=False,
        large_run=False,
    )
    db_session.commit()
    assert python.profiles_refreshed == len(ids)
    assert native == {
        p.entity_id: _profile_state(p)
        for p in db_session.exec(select(EntityProfile).where(EntityProfile.entity_id.in_(ids)))
    }


@pytest.mark.parametrize("scope", ["tenant", "project", "branch"])
def test_staging_excludes_profile_from_another_scope(db_session, project, scope):
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="account",
        canonical_name="Scoped",
        properties={},
    )
    db_session.add(entity)
    db_session.flush()
    values = {"project_id": project.id, "tenant_id": project.tenant_id}
    if scope == "tenant":
        values["tenant_id"] = uuid.uuid4()
    elif scope == "project":
        other = Project(name="Other", owner_id=project.owner_id, tenant_id=project.tenant_id)
        db_session.add(other)
        db_session.flush()
        values["project_id"] = other.id
    else:
        branch = ProjectBranch(
            name="Other", project_id=project.id, tenant_id=project.tenant_id, clock_at=utcnow()
        )
        db_session.add(branch)
        db_session.flush()
        values["project_branch_id"] = branch.id
    foreign = EntityProfile(
        entity_id=entity.id,
        **values,
        display_name="Foreign",
        source_fingerprint="foreign",
        user_overrides={"display_name": "Do not copy"},
    )
    if scope == "tenant":
        with (
            pytest.raises(IntegrityError, match="access parent belongs to another"),
            db_session.begin_nested(),
        ):
            db_session.add(foreign)
            db_session.flush()
        assert (
            db_session.exec(
                select(EntityProfile).where(EntityProfile.entity_id == entity.id)
            ).first()
            is None
        )
        return
    with selected_branch_scope(values.get("project_branch_id")):
        db_session.add(foreign)
        db_session.commit()
    stage_profile_sources(db_session, [entity.id])
    stage_profile_state(db_session)
    assert db_session.execute(text("SELECT count(*) FROM profile_entities")).scalar() == 1
    assert db_session.execute(text("SELECT count(*) FROM profile_existing")).scalar() == 0
    foreign_version = db_session.execute(
        text("SELECT xmin::text FROM entity_profiles WHERE entity_id=:id"), {"id": entity.id}
    ).scalar_one()
    result = materialize_profiles_set_based(db_session, [entity.id])
    db_session.commit()
    assert result.profiles_materialized == 1
    assert materialize_profiles_set_based(db_session, [entity.id]).profiles_reused == 1
    assert (
        db_session.execute(
            text(
                "SELECT xmin::text FROM entity_profiles WHERE entity_id=:id "
                "AND source_fingerprint='foreign' AND display_name='Foreign'"
            ),
            {"id": entity.id},
        ).scalar_one()
        == foreign_version
    )
    local = db_session.execute(
        text("""
        SELECT display_name FROM entity_profiles WHERE entity_id=:id AND tenant_id=:tenant
          AND project_id=:project AND project_branch_id IS NULL
    """),
        {"id": entity.id, "tenant": project.tenant_id, "project": project.id},
    ).scalar_one()
    assert local == "Scoped"


def test_alias_writeback_is_staged_before_fingerprinting(db_session, project):
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="account",
        canonical_name="Account",
        aliases=["raw"],
        properties={},
    )
    db_session.add(entity)
    db_session.flush()
    db_session.add(
        EntityProfile(
            entity_id=entity.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            display_name="Account",
            source_fingerprint="old",
            user_overrides={"aliases": ["curated"]},
        )
    )
    db_session.commit()
    first = materialize_profiles_set_based(db_session, [entity.id])
    db_session.commit()
    db_session.refresh(entity)
    assert entity.aliases == ["curated"]
    assert first.profiles_refreshed == 1
    before = db_session.execute(
        text("SELECT xmin::text, source_fingerprint FROM entity_profiles WHERE entity_id=:id"),
        {"id": entity.id},
    ).one()
    second = materialize_profiles_set_based(db_session, [entity.id])
    db_session.commit()
    after = db_session.execute(
        text("SELECT xmin::text, source_fingerprint FROM entity_profiles WHERE entity_id=:id"),
        {"id": entity.id},
    ).one()
    assert second.profiles_reused == 1
    assert before == after
