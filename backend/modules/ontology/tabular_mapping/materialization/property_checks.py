"""The entity write path's type check, applied to a mapping's static property cells.

A spreadsheet load is a write like any other: a cell lands in an entity
property, so it is checked against that property's declared type by the same
``coerce_property_value`` the API and agent writes use, and stored in the
normalized form they store (``"true"`` becomes ``True``). A cell the type
cannot hold (``"Yes"`` for a boolean) fails its row, with a message naming the
property, the column, and the value, instead of being stored as text.

Property provenance keeps recording the cell as the source holds it: it is the
evidence of what the source said, and its set-based SQL twin
(``set_based_property_provenance``) reads the same raw cell. A cell the check
refuses never reaches provenance, because its row fails first.

The definition checked against is the entity type's declaration of the
property, else the type this mapping declares for the column. The check is
resolved once per mapped column when the mapping is validated; a column whose
property is text or json is never checked, so the row loop pays nothing for
it: a json cell is already decoded into a JSON-safe value (``_json_safe``),
which is everything a json property accepts.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import (
    PROPERTY_TYPE_JSON,
    PROPERTY_TYPE_STRING,
)
from backend.modules.ontology.property_writes.values import (
    PropertyWriteError,
    coerce_property_value,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError


@dataclass(frozen=True)
class MappedPropertyCheck:
    """One mapped column's type check, resolved once for the whole run."""

    property_name: str
    column: str
    entity_type: str
    definition: Mapping[str, Any]

    def apply(self, value: Any) -> Any:
        """``value`` as stored, or :class:`RowDataError` failing the row."""

        try:
            return coerce_property_value(
                self.property_name, self.definition, value, entity_type=self.entity_type
            )
        except PropertyWriteError as exc:
            raise RowDataError(f"Column {self.column!r}: {exc}") from exc


def mapped_property_checks(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    property_mappings: list[dict[str, str]],
) -> dict[str, MappedPropertyCheck]:
    """Property name -> its check, for every mapped column whose property is typed.

    One read of the entity type's declarations, in the checked-out branch's
    view.
    """

    from backend.modules.ontology.property_writes.schema import (
        mapped_definition,
        write_schemas_by_type,
    )

    if not property_mappings:
        return {}
    schema = write_schemas_by_type(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_types=[entity_type],
        # Declarations only: no history or other-mapping lookups.
        property_names=(),
    ).get(entity_type)
    declared = schema.properties if schema is not None else {}
    checks: dict[str, MappedPropertyCheck] = {}
    for item in property_mappings:
        name = str(item["property"])
        definition = declared.get(name) or mapped_definition(
            name, str(item.get("type") or PROPERTY_TYPE_STRING)
        )
        if definition.get("type") in (None, PROPERTY_TYPE_STRING, PROPERTY_TYPE_JSON):
            continue
        checks[name] = MappedPropertyCheck(
            property_name=name,
            column=str(item["column"]),
            entity_type=entity_type,
            definition=definition,
        )
    return checks


__all__ = ["MappedPropertyCheck", "mapped_property_checks"]
