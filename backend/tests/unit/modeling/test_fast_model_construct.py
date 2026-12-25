"""Unit tests for cached ``fast_model_construct`` used by ``UUIDMixin.model_construct``."""

from __future__ import annotations

import inspect
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.models.fast_construct import fast_model_construct
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution


def test_uuid_mixin_models_match_pydantic_model_construct_layout() -> None:
    pid = uuid.uuid4()
    tid = uuid.uuid4()
    eid = uuid.uuid4()
    rid = uuid.uuid4()

    cases: list[tuple[type[BaseModel], dict[str, Any]]] = [
        (
            Entity,
            {
                "id": eid,
                "project_id": pid,
                "tenant_id": tid,
                "entity_type": "person",
                "canonical_name": "Coach",
                "properties": {"role": "head"},
            },
        ),
        (
            EntityRelationship,
            {
                "id": rid,
                "project_id": pid,
                "tenant_id": tid,
                "from_entity_id": eid,
                "to_entity_id": uuid.uuid4(),
                "relationship_type": "coaches_team",
                "properties": {},
            },
        ),
        (
            OntologyRelationshipContribution,
            {
                "id": uuid.uuid4(),
                "project_id": pid,
                "tenant_id": tid,
                "relationship_type": "coaches_team",
                "from_entity_id": eid,
                "to_entity_id": uuid.uuid4(),
            },
        ),
        (
            EntityTabularContribution,
            {
                "id": uuid.uuid4(),
                "project_id": pid,
                "tenant_id": tid,
                "entity_id": eid,
            },
        ),
        (
            DataTable,
            {
                "id": uuid.uuid4(),
                "project_id": pid,
                "tenant_id": tid,
                "display_name": "roster",
            },
        ),
    ]

    for cls, kwargs in cases:
        reference = BaseModel.model_construct.__func__(cls, **kwargs)  # type: ignore[attr-defined]
        fast = cls.model_construct(**kwargs)
        assert set(fast.__dict__.keys()) == set(reference.__dict__.keys()), cls.__name__
        assert fast.__pydantic_fields_set__ == reference.__pydantic_fields_set__, cls.__name__
        assert fast.__pydantic_extra__ == reference.__pydantic_extra__, cls.__name__
        assert fast.__pydantic_private__ == reference.__pydantic_private__, cls.__name__
        for key, value in kwargs.items():
            assert fast.__dict__[key] == value, (cls.__name__, key)


def test_fast_model_construct_isolates_mutable_defaults_and_respects_fields_set() -> None:
    pid = uuid.uuid4()
    e1 = Entity.model_construct(project_id=pid, entity_type="person", canonical_name="A")
    e2 = Entity.model_construct(project_id=pid, entity_type="person", canonical_name="B")
    assert e1.__dict__["aliases"] is not e2.__dict__["aliases"]
    assert e1.__dict__["properties"] is not e2.__dict__["properties"]
    assert e1.__dict__["id"] != e2.__dict__["id"]

    custom = Entity.model_construct(
        _fields_set={"canonical_name"},
        project_id=pid,
        canonical_name="C",
    )
    assert custom.__pydantic_fields_set__ == {"canonical_name"}


def test_fast_model_construct_handles_validated_factory_extra_aliases_and_post_init() -> None:
    class WithExtrasAndValidatedFactory(BaseModel):
        model_config = ConfigDict(extra="allow")
        a: int = 1
        b: list[int] = [1, 2]
        c: int = Field(default_factory=lambda data: int(data["a"]) + 10)

    m1 = fast_model_construct(WithExtrasAndValidatedFactory, a=5, extra_key="ok")
    m2 = fast_model_construct(WithExtrasAndValidatedFactory, a=7)
    assert m1.a == 5
    assert m1.c == 15
    assert m1.b == [1, 2]
    assert m1.b is not m2.b
    assert m1.__pydantic_extra__ == {"extra_key": "ok"}

    class Aliased(BaseModel):
        value: int = Field(default=1, alias="v")

    aliased = fast_model_construct(Aliased, v=42)
    assert aliased.value == 42

    seen: list[int] = []

    class PostInit(BaseModel):
        x: int = 3

        def model_post_init(self, __context: Any) -> None:
            seen.append(self.x)

    post = fast_model_construct(PostInit, x=9)
    assert post.x == 9
    assert seen == [9]


def test_repeated_model_construct_does_not_call_inspect_signature(monkeypatch) -> None:
    # Warm the per-class plan once.
    Entity.model_construct(project_id=uuid.uuid4(), entity_type="person", canonical_name="Warm")
    EntityRelationship.model_construct(
        project_id=uuid.uuid4(),
        from_entity_id=uuid.uuid4(),
        to_entity_id=uuid.uuid4(),
        relationship_type="knows",
    )

    def _forbid_signature(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("inspect.signature must not run per row in model_construct")

    monkeypatch.setattr(inspect, "signature", _forbid_signature)

    for _ in range(5):
        Entity.model_construct(project_id=uuid.uuid4(), entity_type="person", canonical_name="Hot")
        EntityRelationship.model_construct(
            project_id=uuid.uuid4(),
            from_entity_id=uuid.uuid4(),
            to_entity_id=uuid.uuid4(),
            relationship_type="knows",
        )
