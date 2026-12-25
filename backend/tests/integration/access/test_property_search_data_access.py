"""Property candidate scans apply access before exposing matching identifiers."""

import json
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("target", ["entity", "relationship"])
@pytest.mark.parametrize(
    "column,operator,values",
    [
        ("value_text", "eq", ["Matching text"]),
        ("value_text", "in", ["No match", "Matching text"]),
        ("value_text", "contains", ["%Matching%"]),
        ("value_text", "eq", ["x" * 513]),
        ("value_text", "in", ["No match", "x" * 513]),
        ("value_number", "eq", [10]),
        ("value_number", "neq", [20]),
        ("value_number", "gt", [9]),
        ("value_number", "gte", [10]),
        ("value_number", "lt", [11]),
        ("value_number", "lte", [10]),
        ("value_number", "between", [9, 11]),
        ("value_number", "in", [1, 10]),
        ("value_date", "gte", ["2026-01-01"]),
        ("value_boolean", "eq", [True]),
    ],
)
def test_property_search_never_returns_hidden_or_revoked_identifiers(
    engine, owner_engine, access_fixture: AccessFixture, column, operator, values, target
):
    f = access_fixture
    source = uuid.uuid4()
    ids = []
    targets = []
    matching_text = next(
        (value for value in values if isinstance(value, str) and len(value) > 512),
        "Matching text",
    )
    with Session(owner_engine) as session:
        endpoint = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="Person",
            canonical_name="Other endpoint",
        )
        session.add(endpoint)
        session.flush()
        for key in (f.first, f.second):
            entity = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="Person",
                canonical_name="Property owner",
            )
            session.add(entity)
            session.flush()
            relationship = None
            if target == "relationship":
                relationship = EntityRelationship(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    from_entity_id=entity.id,
                    to_entity_id=endpoint.id,
                    relationship_type="associated_with",
                )
                session.add(relationship)
                session.flush()
            row = OntologyPropertyValue(
                tenant_id=f.tenant,
                project_id=f.project,
                target_kind=target,
                entity_id=entity.id if target == "entity" else None,
                relationship_id=relationship.id if relationship else None,
                property_name="metric",
                raw_text="Matching text",
                value_text=matching_text,
                value_number=10,
                value_boolean=True,
                value_date=date(2026, 1, 1),
            )
            session.add(row)
            session.flush()
            ids.append(row.id)
            targets.append(entity.id if target == "entity" else relationship.id)
            tuple_id = intern_requirements(
                session,
                f.project,
                AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({key}))})),
            )
            session.execute(
                text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
                {"tuple": tuple_id, "id": entity.id},
            )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()

    def candidates(target_ids=None):
        with Session(engine) as session:
            return set(
                session.execute(
                    text(
                        "SELECT lodge_property_value_candidate_ids(:p, 'metric', :c, :op, "
                        "CAST(:v AS jsonb), :target, CAST(:ids AS uuid[]))"
                    ),
                    {
                        "p": f.project,
                        "c": column,
                        "op": operator,
                        "v": json.dumps(values),
                        "target": target,
                        "ids": target_ids,
                    },
                ).scalars()
            )

    def scoped_targets(*, set_based):
        from backend.modules.ontology.property_filters import (
            PropertyFilter,
            property_filter_text_clauses,
        )

        filter_values = ["Matching"] if operator == "contains" else [str(v) for v in values]
        clauses, params = property_filter_text_clauses(
            [PropertyFilter("metric", operator, filter_values)],
            definitions_by_name={
                "metric": SimpleNamespace(
                    value_type={
                        "value_number": "number",
                        "value_date": "date",
                        "value_boolean": "boolean",
                        "value_text": "string",
                    }[column]
                )
            },
            preserve_entity_scope=not set_based,
            set_based_entity_ids_param="scope_ids" if set_based else None,
        )
        params.update(project_id=f.project, tenant_id=f.tenant, scope_ids=targets)
        with Session(engine) as session:
            return set(
                session.execute(
                    text(
                        "SELECT entity_row.id FROM entities entity_row "
                        "WHERE entity_row.project_id=:project_id AND " + " AND ".join(clauses)
                    ),
                    params,
                ).scalars()
            )

    with tenant_scope(f.tenant), principal_scope(f.principal):
        assert candidates() == {ids[0]}
        if target == "entity":
            assert scoped_targets(set_based=False) == {targets[0]}
            assert scoped_targets(set_based=True) == {targets[0]}
        assert candidates([targets[0]]) == {ids[0]}
        assert not candidates([targets[1]])
    with tenant_scope(f.tenant), principal_scope(None):
        assert not candidates()
        if target == "entity":
            assert not scoped_targets(set_based=False)
            assert not scoped_targets(set_based=True)
    with tenant_scope(uuid.uuid4()), principal_scope(f.principal):
        assert not candidates()
        if target == "entity":
            assert not scoped_targets(set_based=False)
            assert not scoped_targets(set_based=True)
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=source
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal):
        assert not candidates()
        if target == "entity":
            assert not scoped_targets(set_based=False)
            assert not scoped_targets(set_based=True)
