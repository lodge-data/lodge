"""Shared pieces of response models that describe an existing JSON body exactly."""

from __future__ import annotations

from typing import Annotated

from pydantic import (
    BaseModel,
    SerializerFunctionWrapHandler,
    WithJsonSchema,
    model_serializer,
)

#: A timestamp already written as text. Typing it ``datetime`` would rewrite its
#: ``+00:00`` offset as ``Z``.
IsoTimestamp = Annotated[str, WithJsonSchema({"type": "string", "format": "date-time"})]


class SparseResponse(BaseModel):
    """A body whose optional fields are absent, not null, when they do not apply.

    A field the builder set to ``None`` is still sent as ``null``. The model
    does this itself, so every route that serves it answers alike, public app
    reads included.
    """

    @model_serializer(mode="wrap")
    def _omit_absent(self, handler: SerializerFunctionWrapHandler):
        # No return annotation: pydantic would publish it in place of the fields.
        body = handler(self)
        return {name: value for name, value in body.items() if name in self.model_fields_set}
