"""The entity-type control ladder must be writable, readable, and symmetric.

An agent tool that accepts a field, returns no error, and discards the write is
the worst failure shape this surface has: the readback is rendered from the
unchanged row, so it reports success beside a stale value, and the only
available reading is "this field is immutable". A real build session drew
exactly that conclusion about ``stratum``, worked around a constraint that did
not exist, and left two entity-type names permanently occupied by deprecated
tombstones.

The fix was one dict entry. This contract is the part that keeps it fixed:
create, update, and the payload are checked against one declared ladder, so the
next field to land in only one of them fails here instead of in a build session.
"""

from __future__ import annotations

import inspect

import pytest

from backend.api.admin_entity.type_schemas import EntityTypeUpdate
from backend.core.agent.ontology_workspace.control_schema import (
    CONTROL_ONTOLOGY_WORKSPACE_SCHEMA,
)
from backend.core.agent.ontology_workspace.definition_helpers import (
    ENTITY_TYPE_CLEARABLE_FIELDS,
    ENTITY_TYPE_WRITABLE_FIELDS,
    _entity_type_create_kwargs,
    _entity_type_payload,
    _entity_type_update_kwargs,
)
from backend.modules.ontology.entity_types import (
    create_type_definition,
    update_type_definition,
)

pytestmark = pytest.mark.unit

#: ``name`` is create-only: it is scope-immutable afterwards, so the update
#: ladder addresses the row with it rather than writing it.
_CREATE_ONLY = frozenset({"name"})

#: Passed explicitly at the call site rather than through either builder,
#: because it is a promise to finish a paged placement that only the ontology
#: workspace can keep.
_CALL_SITE_ONLY = frozenset({"defer_geo_placement", "created_by", "tenant_id", "project_id"})

#: How the update ladder expresses "blank this", which create has no need for.
_UPDATE_ONLY = frozenset({"clear_fields"})


def _create_keys() -> frozenset[str]:
    return frozenset(_entity_type_create_kwargs({"name": "x", "display_name": "X"}))


def _update_keys() -> frozenset[str]:
    class _Row:
        properties: list = []
        operational_config: dict = {}
        geo_binding: dict = {}
        geo_track_binding: dict = {}
        time_binding: dict = {}
        type_aliases: list = []
        summary_card: dict = {}

    return frozenset(_entity_type_update_kwargs({}, _Row()))


def test_both_ladders_cover_every_declared_writable_field() -> None:
    declared = frozenset(ENTITY_TYPE_WRITABLE_FIELDS)
    assert declared - _create_keys() == frozenset()
    assert declared - _update_keys() == frozenset()


def test_the_agent_can_write_every_field_a_person_can() -> None:
    """A person sets it in the Data Map; the agent's tool must take it too.

    The app rules told the agent to set ``avatar_property``, which only the
    HTTP route accepted, so a build stopped short of showing its photos.
    """

    on_the_route = frozenset(EntityTypeUpdate.model_fields) - _CALL_SITE_ONLY - _UPDATE_ONLY
    assert on_the_route - frozenset(ENTITY_TYPE_WRITABLE_FIELDS) == frozenset()

    described = frozenset(CONTROL_ONTOLOGY_WORKSPACE_SCHEMA["parameters"]["properties"])
    assert frozenset(ENTITY_TYPE_WRITABLE_FIELDS) - described == frozenset()


def test_neither_ladder_writes_a_field_the_other_cannot() -> None:
    """The asymmetry check. ``stratum`` failed exactly this assertion."""

    create_only = _create_keys() - _update_keys()
    update_only = _update_keys() - _create_keys()
    assert create_only == _CREATE_ONLY
    assert update_only == _UPDATE_ONLY


def test_the_services_accept_every_field_the_ladders_send() -> None:
    """A ladder key the service does not take is a TypeError at write time."""

    create_params = frozenset(inspect.signature(create_type_definition).parameters)
    update_params = frozenset(inspect.signature(update_type_definition).parameters)
    assert _create_keys() - create_params == frozenset()
    assert _update_keys() - update_params == frozenset()


def test_every_writable_field_is_visible_in_the_readback() -> None:
    """A field the agent can write but cannot read back is unverifiable."""

    class _Row:
        id = "00000000-0000-4000-8000-000000000000"
        name = "x"
        display_name = "X"
        description = None
        stratum = "world"
        parent_type = None
        properties: list = []
        operational_config: dict = {}
        geo_binding: dict = {}
        geo_track_binding: dict = {}
        time_binding: dict = {}
        type_aliases: list = []
        icon = None
        color = None
        avatar_property = None
        deprecated_at = None
        summary_card: dict = {}
        updated_at = None
        created_at = None

    rendered = frozenset(_entity_type_payload(_Row()))
    assert frozenset(ENTITY_TYPE_WRITABLE_FIELDS) - rendered == frozenset()


def test_every_clearable_field_is_a_declared_writable_field() -> None:
    assert frozenset(ENTITY_TYPE_CLEARABLE_FIELDS) <= frozenset(ENTITY_TYPE_WRITABLE_FIELDS)


def test_clearable_fields_are_the_ones_the_service_can_blank() -> None:
    """``clear_fields`` is only honoured for keys the service tests for.

    A field named here that ``update_type_definition`` never inspects would
    make the tool report a clear it silently ignored.
    """

    source = inspect.getsource(update_type_definition)
    for field in ENTITY_TYPE_CLEARABLE_FIELDS:
        assert f'"{field}" in clear_fields' in source
