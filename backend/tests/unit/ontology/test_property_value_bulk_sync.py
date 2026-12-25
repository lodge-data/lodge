"""The bulk typed-value sync must be indistinguishable from the per-entity path.

``sync_property_values_for_entity_ids`` was rewritten from per-row ORM churn,
which is far too slow for large runs, to memory-compared multi-row upserts. The single-entity path
(``sync_entity_property_values``) is untouched and serves as the reference:
twin entities synced through each path must produce identical typed rows.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.bulk_writes import (
    _VALUE_COLUMNS,
    upsert_property_values,
)
from backend.modules.ontology.property_values.service import (
    sync_entity_property_values,
    sync_property_values_for_entity_ids,
    sync_property_values_for_new_entity_ids,
)

pytestmark = pytest.mark.integration

_PROPS = {
    "tier": "Gold ",
    "capacity": "412.5",
    "commissioned": "2021-03-04",
    "active": "yes",
    "undeclared_key": "never typed",
    "blank": "",
}


def _definitions(db_session: Session, project: Project) -> None:
    for name, value_type, extra in (
        ("tier", "enum", {"enum_values": ["gold", "silver"], "value_aliases": {"Gold": "gold"}}),
        ("capacity", "number", {}),
        ("commissioned", "date", {}),
        ("active", "boolean", {}),
    ):
        db_session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                value_type=value_type,
                **extra,
            )
        )
    db_session.commit()


def _entity(db_session: Session, project: Project, props: dict) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name=f"Facility {uuid.uuid4()}",
        properties=dict(props),
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def _typed_rows(db_session: Session, entity_id: uuid.UUID) -> dict[str, tuple]:
    return {
        row.property_name: (
            row.value_type,
            row.raw_text,
            row.value_text,
            row.value_number,
            row.value_boolean,
            row.value_date,
            row.parse_status,
            row.target_kind,
            row.tenant_id,
            row.project_id,
        )
        for row in db_session.exec(
            select(OntologyPropertyValue).where(col(OntologyPropertyValue.entity_id) == entity_id)
        ).all()
    }


def test_bulk_sync_matches_the_single_entity_reference_path(
    db_session: Session, project: Project
) -> None:
    _definitions(db_session, project)
    reference = _entity(db_session, project, _PROPS)
    bulk = _entity(db_session, project, _PROPS)

    sync_entity_property_values(db_session, reference)
    changed = sync_property_values_for_entity_ids(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[bulk.id],
    )
    db_session.commit()

    reference_rows = _typed_rows(db_session, reference.id)
    bulk_rows = _typed_rows(db_session, bulk.id)
    assert set(reference_rows) == {"tier", "capacity", "commissioned", "active"}
    assert bulk_rows == reference_rows
    assert changed == 4


def test_bulk_sync_query_count_is_page_bounded(db_session: Session, project: Project) -> None:
    """Hundreds of entities do not turn typed indexing into per-entity SQL."""

    _definitions(db_session, project)
    entities = [_entity(db_session, project, {"capacity": str(index)}) for index in range(501)]
    entity_ids = [entity.id for entity in entities]
    statements = 0

    def count_statement(*_args) -> None:
        nonlocal statements
        statements += 1

    event.listen(db_session.bind, "before_cursor_execute", count_statement)
    changed = sync_property_values_for_entity_ids(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=entity_ids,
    )
    event.remove(db_session.bind, "before_cursor_execute", count_statement)

    assert changed == 501
    # Two pages, each reading existing rows, entities and their restricted values,
    # then one set-based write in a savepoint; the
    # definition and geo-binding lookups are once per call, not per entity (the
    # definition lookup is a version probe and, in a writing transaction, a load).
    assert statements <= 16


def test_bulk_sync_updates_deletes_and_is_idempotent(db_session: Session, project: Project) -> None:
    _definitions(db_session, project)
    entity = _entity(db_session, project, _PROPS)
    sync_property_values_for_entity_ids(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_ids=[entity.id]
    )
    db_session.commit()

    # Idempotent: a second pass over unchanged properties writes nothing.
    assert (
        sync_property_values_for_entity_ids(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_ids=[entity.id],
        )
        == 0
    )

    # A changed value updates in place; a vanished key deletes its row.
    updated = dict(_PROPS)
    updated["capacity"] = "999"
    del updated["tier"]
    entity.properties = updated
    db_session.add(entity)
    db_session.commit()
    changed = sync_property_values_for_entity_ids(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_ids=[entity.id]
    )
    db_session.commit()
    assert changed == 2
    rows = _typed_rows(db_session, entity.id)
    assert "tier" not in rows
    assert float(rows["capacity"][3]) == 999.0


def test_typed_value_upsert_skips_unchanged_conflicts(
    db_session: Session, project: Project
) -> None:
    _definitions(db_session, project)
    entity = _entity(db_session, project, {"capacity": "412.5"})
    sync_property_values_for_entity_ids(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_ids=[entity.id]
    )
    db_session.flush()
    row = db_session.exec(
        select(OntologyPropertyValue).where(
            col(OntologyPropertyValue.entity_id) == entity.id,
            col(OntologyPropertyValue.property_name) == "capacity",
        )
    ).one()
    before_ctid = db_session.execute(
        text("SELECT ctid::text FROM ontology_property_values WHERE id=:id"), {"id": row.id}
    ).scalar_one()
    before_updated_at = row.updated_at
    value = {column: getattr(row, column) for column in _VALUE_COLUMNS}
    value["id"] = uuid.uuid4()

    upsert_property_values(db_session, values=[value])
    db_session.flush()
    unchanged_ctid = db_session.execute(
        text("SELECT ctid::text FROM ontology_property_values WHERE id=:id"), {"id": row.id}
    ).scalar_one()
    assert unchanged_ctid == before_ctid
    assert db_session.get(OntologyPropertyValue, row.id).updated_at == before_updated_at

    value.update(raw_text="999", value_text="999", value_number=999.0)
    upsert_property_values(db_session, values=[value])
    db_session.flush()
    changed_ctid = db_session.execute(
        text("SELECT ctid::text FROM ontology_property_values WHERE id=:id"), {"id": row.id}
    ).scalar_one()
    assert changed_ctid != before_ctid
    db_session.expire_all()
    assert db_session.get(OntologyPropertyValue, row.id).raw_text == "999"


def test_new_entity_fast_path_matches_reference_for_simple_text(
    db_session: Session, project: Project
) -> None:
    for name, value_type in (("label", "string"), ("website", "url")):
        db_session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                value_type=value_type,
            )
        )
    db_session.commit()
    properties = {"label": "  Lodge  ", "website": "https://lodge.local"}
    reference = _entity(db_session, project, properties)
    fast = _entity(db_session, project, properties)

    sync_entity_property_values(db_session, reference)
    changed = sync_property_values_for_new_entity_ids(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[fast.id],
    )
    db_session.commit()

    assert _typed_rows(db_session, fast.id) == _typed_rows(db_session, reference.id)
    assert changed == 2


def test_new_entity_fast_path_supports_migrated_json_entity_properties(
    db_session: Session, project: Project
) -> None:
    """Production inherited a JSON column even though the ORM now declares JSONB."""

    entity_id = uuid.uuid4()
    db_session.execute(
        text("CREATE TEMP TABLE entities (LIKE public.entities INCLUDING DEFAULTS) ON COMMIT DROP")
    )
    db_session.execute(
        text("ALTER TABLE entities ALTER COLUMN properties TYPE json USING properties::json")
    )
    db_session.execute(
        text(
            "CREATE TEMP TABLE ontology_property_definitions "
            "(LIKE public.ontology_property_definitions INCLUDING DEFAULTS) "
            "ON COMMIT DROP"
        )
    )
    db_session.execute(
        text(
            "CREATE TEMP TABLE ontology_property_values "
            "(LIKE public.ontology_property_values INCLUDING DEFAULTS) ON COMMIT DROP"
        )
    )
    db_session.execute(
        text(
            """
            INSERT INTO entities (
                id, created_at, updated_at,
                tenant_id, project_id, project_branch_id,
                entity_type, canonical_name, aliases, properties,
                mention_count, source_documents, context_summary, review_status
            ) VALUES (
                :entity_id, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                :tenant_id, :project_id, NULL,
                'fixture', 'JSON compatibility fixture', ARRAY[]::varchar[],
                CAST(:properties AS json), 1, ARRAY[]::varchar[], '', 'accepted'
            )
            """
        ),
        {
            "entity_id": entity_id,
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "properties": '{"label":"Kitchen cup"}',
        },
    )
    db_session.execute(
        text(
            """
            INSERT INTO ontology_property_definitions (
                id, created_at, updated_at,
                tenant_id, project_id, project_branch_id,
                name, display_name, value_type,
                enum_values, aliases, value_aliases
            ) VALUES (
                gen_random_uuid(), CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                :tenant_id, :project_id, NULL,
                'label', 'Label', 'string', '[]'::jsonb, '[]'::jsonb, '{}'::jsonb
            )
            """
        ),
        {"tenant_id": project.tenant_id, "project_id": project.id},
    )

    changed = sync_property_values_for_new_entity_ids(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[entity_id],
    )

    value = db_session.scalar(
        text(
            "SELECT value_text FROM ontology_property_values "
            "WHERE entity_id = :entity_id AND property_name = 'label'"
        ),
        {"entity_id": entity_id},
    )
    assert changed == 1
    assert value == "Kitchen cup"


def test_new_entity_fast_path_falls_back_for_mixed_property_types(
    db_session: Session, project: Project
) -> None:
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="label",
            value_type="string",
        )
    )
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="capacity",
            value_type="number",
        )
    )
    db_session.commit()
    properties = {"label": "Facility", "capacity": "412.5"}
    reference = _entity(db_session, project, properties)
    fast = _entity(db_session, project, properties)

    sync_entity_property_values(db_session, reference)
    changed = sync_property_values_for_new_entity_ids(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[fast.id],
    )
    db_session.commit()

    assert _typed_rows(db_session, fast.id) == _typed_rows(db_session, reference.id)
    assert changed == 2


def test_branch_scope_matches_the_reference_path_exactly(
    db_session: Session, project: Project
) -> None:
    """Under a branch, BOTH paths see no Main typed rows and write branch rows.

    Probed directly: the select hook EXACT-scopes this table (raw and ORM
    selects alike) — typed rows are branch-local, never overlaid. So a
    branch sync of a Main entity must create fresh branch-stamped rows and
    leave the Main rows untouched, identically through the bulk path and
    the single-entity reference path.
    """
    from datetime import datetime, timezone

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    _definitions(db_session, project)
    reference = _entity(db_session, project, {"tier": "Gold"})
    bulk = _entity(db_session, project, {"tier": "Gold"})
    for entity in (reference, bulk):
        sync_property_values_for_entity_ids(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_ids=[entity.id],
        )
    db_session.commit()

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"typed-{uuid.uuid4()}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()

    reference.properties = {"tier": "Silver"}
    bulk.properties = {"tier": "Silver"}
    db_session.add(reference)
    db_session.add(bulk)
    db_session.commit()
    with selected_branch_scope(branch.id):
        sync_entity_property_values(db_session, reference)
        sync_property_values_for_entity_ids(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_ids=[bulk.id],
        )
        db_session.commit()

    for entity in (reference, bulk):
        rows = db_session.exec(
            select(OntologyPropertyValue)
            .where(col(OntologyPropertyValue.entity_id) == entity.id)
            .execution_options(include_all_project_branches=True)
        ).all()
        by_branch = {row.project_branch_id: row.raw_text for row in rows}
        assert by_branch.get(None) == "Gold", "the Main row must be untouched"
        assert by_branch.get(branch.id) == "Silver", "the branch row must exist"
        assert len(rows) == 2


def test_selected_property_sync_leaves_unselected_rows_intact(db_session, project):
    from backend.modules.ontology.property_values.entity_bulk import (
        sync_existing_entity_property_values,
    )

    _definitions(db_session, project)
    entity = _entity(db_session, project, _PROPS)
    sync_property_values_for_entity_ids(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_ids=[entity.id]
    )
    db_session.commit()
    before = _typed_rows(db_session, entity.id)
    entity.properties = {"capacity": "999"}
    db_session.add(entity)
    db_session.commit()
    kwargs = dict(tenant_id=project.tenant_id, project_id=project.id, entity_ids=[entity.id])
    assert sync_existing_entity_property_values(db_session, **kwargs, property_names=[]) == 0
    assert _typed_rows(db_session, entity.id) == before
    assert (
        sync_existing_entity_property_values(db_session, **kwargs, property_names=["capacity"]) == 1
    )
    db_session.commit()
    after = _typed_rows(db_session, entity.id)
    assert float(after.pop("capacity")[3]) == 999
    before.pop("capacity")
    assert after == before
    entity.properties = {}
    db_session.add(entity)
    db_session.commit()
    assert (
        sync_existing_entity_property_values(db_session, **kwargs, property_names=["capacity"]) == 1
    )
    db_session.commit()
    assert _typed_rows(db_session, entity.id) == before
