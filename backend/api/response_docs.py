"""Document a response shape in OpenAPI without changing how it is served.

Several routes return dicts built by shared renderers whose keys vary with
read policy, branch scope, and query flags. Declaring a Pydantic model as
``response_model`` would make FastAPI validate the dict into that model and
serialise the model instead: an absent optional key would come back as an
explicit ``null``, and a value the model types too narrowly would turn a
working response into a 500.

``documented(Model)`` keeps the route's runtime field a plain ``dict`` (or
``list[dict]``), so validation and JSON encoding are byte-for-byte what they
were, while OpenAPI and the generated clients see ``Model``. Models used
this way set ``extra="allow"`` so the schema says undeclared keys may appear,
and generated clients keep them in ``additional_properties``.

The models are not checked against live payloads at runtime, so each one has
a test that calls the real route and asserts every returned key is declared.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, core_schema


class OpenResponse(BaseModel):
    """Base for response models that tolerate keys they do not declare."""

    model_config = ConfigDict(extra="allow")


class _SchemaOf:
    def __init__(self, model: type[BaseModel], *, many: bool = False) -> None:
        self._model = model
        self._many = many

    def __get_pydantic_json_schema__(
        self, _core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        # Point at the model through a definition reference so it becomes a
        # named component; handing over the model schema itself lets pydantic
        # inline a model that has no nested models as an anonymous object.
        model_schema: Any = self._model.__pydantic_core_schema__
        definitions: list[CoreSchema] = []
        if model_schema["type"] == "definitions":
            definitions = list(model_schema["definitions"])
            model_schema = model_schema["schema"]
        if model_schema["type"] == "definition-ref":
            ref = model_schema["schema_ref"]
        else:
            ref = model_schema["ref"]
            definitions.append(model_schema)
        reference = core_schema.definition_reference_schema(ref)
        schema = core_schema.definitions_schema(
            core_schema.list_schema(reference) if self._many else reference,
            definitions,
        )
        return handler(schema)


def documented(model: type[BaseModel]) -> Any:
    """A ``dict`` response field whose OpenAPI schema is ``model``."""

    return Annotated[dict[str, Any], _SchemaOf(model)]


def documented_list(model: type[BaseModel]) -> Any:
    """A ``list[dict]`` response field whose OpenAPI schema is ``list[model]``."""

    return Annotated[list[dict[str, Any]], _SchemaOf(model, many=True)]


def documented_type(response_model: Any) -> Any:
    """The model type a ``documented`` field stands for, or None."""

    for meta in getattr(response_model, "__metadata__", ()):
        if isinstance(meta, _SchemaOf):
            return list.__class_getitem__(meta._model) if meta._many else meta._model
    return None


__all__ = ["OpenResponse", "documented", "documented_list", "documented_type"]
