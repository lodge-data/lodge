"""The type-level avatar binding names one of the type's own image URL properties."""

from __future__ import annotations

import pytest

from backend.modules.ontology.entity_types.validation import (
    InvalidPropertyError,
    validate_avatar_property,
)

_PROPS = [
    {"name": "image_url", "type": "url"},
    {"name": "logo", "type": "string"},
    {"name": "signal_date", "type": "date"},
]


def test_a_url_or_string_property_is_accepted() -> None:
    validate_avatar_property("image_url", properties=_PROPS)
    validate_avatar_property("logo", properties=_PROPS)


def test_an_undeclared_or_wrongly_typed_property_is_refused() -> None:
    with pytest.raises(InvalidPropertyError, match="not a declared property"):
        validate_avatar_property("thumbnail", properties=_PROPS)
    with pytest.raises(InvalidPropertyError, match="declared type 'date'"):
        validate_avatar_property("signal_date", properties=_PROPS)
