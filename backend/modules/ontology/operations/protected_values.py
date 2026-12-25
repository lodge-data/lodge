"""Which readable records hold a protected value the caller is not cleared for.

Row-level security already leaves those values out of everything the caller
reads. Operation surfaces also carry text derived from the real values (an
execution error, a result, a frozen graph or world snapshot), so they must know
which records withheld something and withhold that derived text too.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.hidden_target_fields import (
    hidden_fields_refuse,
    hidden_target_fields,
    policy_fields,
)
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.permissions.data_access.operation_requirements import admitted_tuple_evidence
from backend.modules.permissions.data_access.record_admission import (
    assert_governed,
    operation_denials,
)

# An execution error can quote values that the reader's projection withheld.
WITHHELD_ERROR = (
    "this run's payload does not validate; the details are withheld because they "
    "would reveal a value you are not authorized to read"
)

_HIDDEN_PROTECTED_VALUES = {
    AssetKind.ENTITY: "lodge_property_hidden_entities",
    AssetKind.RELATIONSHIP: "lodge_property_hidden_relationships",
}


def withheld_record_ids(
    session: Session, kind: AssetKind, ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The subset of ``ids`` with a protected value withheld from the principal.

    One statement for the batch, on the caller's governed connection.
    """

    if not ids:
        return set()
    assert_governed(session)
    function = _HIDDEN_PROTECTED_VALUES[kind]
    return set(
        session.execute(
            text(
                "SELECT requested FROM unnest(CAST(:ids AS uuid[])) AS requested "
                f"WHERE requested = ANY(ARRAY(SELECT {function}()))"
            ),
            {"ids": list(ids)},
        ).scalars()
    )


def withheld_disclosure_ids(
    session: Session, project_id: uuid.UUID, kind: AssetKind, ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Records whose read or ambient public-release projection withholds values."""
    withheld = withheld_record_ids(session, kind, ids)
    withheld.update(
        target_id
        for target_id, names in operation_denials(session, project_id, kind, ids, "read").items()
        if names
    )
    return withheld


def effect_properties(
    session: Session, entity: Any, names: Collection[str] | None = None
) -> dict[str, Any]:
    """Read complete selected effect inputs, refusing hidden values before defaults.

    The evidence probe distinguishes an absent field from one stored behind an
    unmet requirement. Readable protected values are then rejoined through the
    same renderer as ordinary entity reads.
    """
    assert_governed(session)
    try:
        with session.begin_nested():
            admitted_tuple_evidence(
                session, entity.project_id, AssetKind.ENTITY, entity.id, "read", properties=names
            )
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) != "42501":
            raise
        raise OperationValidationError("operation input includes values you can't read") from exc
    rendered = render_entity(session, entity)
    if rendered is None:
        raise OperationValidationError("operation input includes records you can't read")
    return dict(rendered["properties"])


def policy_target_properties(session: Session, operation_type: Any, target: Any) -> dict[str, Any]:
    """The target values the action's policy decides on, for a caller who may run it.

    Refuses an action that would read or change a field of the target the caller
    can't see, before it is proposed, approved into effect or executed.
    """
    hidden = hidden_target_fields(session, [target.id]).get(target.id, set())
    if hidden_fields_refuse(operation_type, hidden):
        raise OperationValidationError(
            "This action uses values on this record that you can't read."
        )
    names = policy_fields(operation_type)
    return effect_properties(session, target, names) if names else {}


__all__ = [
    "WITHHELD_ERROR",
    "effect_properties",
    "policy_target_properties",
    "withheld_disclosure_ids",
    "withheld_record_ids",
]
