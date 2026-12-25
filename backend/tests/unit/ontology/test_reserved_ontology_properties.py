"""Lodge's reserved property namespace cannot be written through a property bag.

Names beginning with ``__lodge_`` belong to Lodge itself (the database stores a
protected context summary under one, and refuses retired access-configuration
keys). A property write that reaches the namespace is refused, never dropped.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.registry.reserved_properties import (
    RESERVED_PROPERTY_PREFIX,
    ReservedPropertyError,
    reject_reserved_properties,
)
from backend.modules.ontology.entity_profiles.shared import (
    bounded_property_name,
    public_entity_properties,
)

#: Any name in the reserved namespace, including one Lodge never used.
RESERVED_KEY = f"{RESERVED_PROPERTY_PREFIX}anything__"


def test_guard_rejects_the_reserved_namespace() -> None:
    with pytest.raises(ReservedPropertyError) as excinfo:
        reject_reserved_properties({"name": "ok", RESERVED_KEY: {"object": "admin"}})
    assert excinfo.value.key == RESERVED_KEY


def test_guard_allows_ordinary_properties() -> None:
    reject_reserved_properties({"name": "ok", "ssn": "redact me"})
    reject_reserved_properties({})
    reject_reserved_properties(None)


def test_guard_rejects_rather_than_dropping() -> None:
    """Silently dropping would let a caller believe it set the key."""
    payload = {RESERVED_KEY: None}
    with pytest.raises(ReservedPropertyError):
        reject_reserved_properties(payload)
    assert RESERVED_KEY in payload, "the guard must not mutate the caller's dict"


def test_create_entity_refuses_the_reserved_namespace(db_session: Session) -> None:
    """The guard sits at the registry writer, so it covers every caller.

    Extraction writes model-derived properties, so a document could otherwise talk
    an extractor into emitting the key.
    """
    from backend.core.ontology.registry.core import create_entity

    with pytest.raises(ReservedPropertyError):
        create_entity(
            db_session,
            uuid.uuid4(),
            "person",
            "Ada",
            properties={RESERVED_KEY: {"object": {"min_role": "admin"}}},
        )


def test_manual_write_request_rejects_the_reserved_namespace() -> None:
    """At the API boundary this is a 422, not an unhandled ValueError."""
    from pydantic import ValidationError

    from backend.api.ontology.manual_writes import EntityCreateRequest
    from backend.api.ontology.relationship_writes import RelationshipCreateRequest

    with pytest.raises(ValidationError):
        EntityCreateRequest(
            project_id=uuid.uuid4(),
            entity_type="person",
            canonical_name="Ada",
            properties={RESERVED_KEY: {"object": {"min_role": "admin"}}},
        )
    with pytest.raises(ValidationError):
        RelationshipCreateRequest(
            project_id=uuid.uuid4(),
            from_entity_id=uuid.uuid4(),
            to_entity_id=uuid.uuid4(),
            relationship_type="knows",
            properties={RESERVED_KEY: "anything"},
        )

    # An ordinary body still validates.
    ok = EntityCreateRequest(
        project_id=uuid.uuid4(),
        entity_type="person",
        canonical_name="Ada",
        properties={"role": "engineer"},
    )
    assert ok.properties == {"role": "engineer"}


def test_profiles_never_read_or_accept_the_reserved_namespace() -> None:
    assert public_entity_properties({"name": "ok", RESERVED_KEY: 1}) == {"name": "ok"}
    with pytest.raises(ValueError):
        bounded_property_name(RESERVED_KEY)
    assert bounded_property_name("lodge_note") == "lodge_note"
