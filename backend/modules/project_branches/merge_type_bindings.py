"""Re-derive Main's placement and time windows when a type's bindings merge.

Promotion copies ``geo_binding`` and ``time_binding`` onto Main's entity type,
but nothing re-runs the passes those declarations drive. These run them, at
Main scope, for every promoted, merged or deleted entity type, whatever its
size: a merge runs in a worker, so the request caps of the type editor do not
apply (a 12,797-game type once failed a merge on them).
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import main_branch_scope_for_promotion
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.modules.ontology.entity_types.time_binding import apply_time_binding_change
from backend.modules.ontology.geo.bindings import apply_geo_binding_change


def promote_type_bindings(
    session: Session,
    row: Any,
    *,
    previous_geo: dict[str, Any],
    previous_time: dict[str, Any],
    removed: bool = False,
) -> None:
    """Apply both binding transitions from Main's previous state to ``row``'s."""

    _promote_geo_binding(
        session,
        row,
        previous_binding=previous_geo,
        next_binding={} if removed else dict(getattr(row, "geo_binding", None) or {}),
    )
    _promote_time_binding(
        session,
        row,
        previous_binding=previous_time,
        next_binding={} if removed else dict(getattr(row, "time_binding", None) or {}),
    )


def _promote_geo_binding(
    session: Session,
    row: Any,
    *,
    previous_binding: dict[str, Any],
    next_binding: dict[str, Any],
) -> None:
    """Place Main's entities after a branch's geo binding lands on Main.

    Promotion is a generic column copy, so ``geo_binding`` arrives on Main
    correctly but nothing runs the placement pass. Without this, declaring a
    binding inside a branch (which is where a change is supposed to be
    reviewed) merges to a Main map that is permanently empty.

    Runs at Main scope: the merge executes inside the branch's scope, so an
    ambient placement pass would read and write the branch's rows instead of
    Main's. That scope is the ONLY thing promotion adds to the transition; the
    transition itself is ``apply_geo_binding_change``, exactly as the type
    editor and the property rename run it.
    """

    if not isinstance(row, EntityTypeDefinition):
        return
    with main_branch_scope_for_promotion(session):
        apply_geo_binding_change(
            session,
            project_id=row.project_id,
            tenant_id=row.tenant_id,
            entity_type=row.name,
            previous_binding=previous_binding,
            next_binding=next_binding,
            in_request=False,
        )


def _promote_time_binding(
    session: Session,
    row: Any,
    *,
    previous_binding: dict[str, Any],
    next_binding: dict[str, Any],
) -> None:
    """Re-derive Main's entity windows after a branch's time binding lands.

    The twin of :func:`_promote_geo_binding`, for the same reason and at the
    same scope: promotion copies the ``time_binding`` column onto Main, but
    nothing re-derives Main's ``valid_from``/``valid_to``, so a binding
    declared inside a branch would merge to a Main whose entities are all
    still timeless and whose replay clock hides nothing.
    """

    if not isinstance(row, EntityTypeDefinition):
        return
    with main_branch_scope_for_promotion(session):
        apply_time_binding_change(
            session,
            project_id=row.project_id,
            tenant_id=row.tenant_id,
            entity_type=row.name,
            previous_binding=previous_binding,
            next_binding=next_binding,
            in_request=False,
        )


__all__ = ["promote_type_bindings"]
