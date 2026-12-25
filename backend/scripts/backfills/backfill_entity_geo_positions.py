"""Rebuild ``entity_geo_positions`` for a project from its declared bindings.

Placement rows are a DERIVED sidecar: normal writes keep them in sync inline
(declaring a binding places the type's entities in the same transaction, and
every entity write re-resolves that entity). This script is the ops re-run for
the two cases inline writes cannot cover:

* a data repair upstream corrected coordinates without touching Lodge, or a
  placement-logic fix changed how a value resolves;
* a type has more entities than :data:`GEO_INLINE_PLACEMENT_LIMIT`, so saving
  its binding refuses the in-request pass and points here. Placement runs in
  committed batches with no request to time out.

Main scope only. A project branch resolves its own placement from inside the
branch; this script deliberately does not reach into one.

Usage:
    uv run python -m backend.scripts.backfills.backfill_entity_geo_positions --project-id <uuid>
    uv run python -m backend.scripts.backfills.backfill_entity_geo_positions \
        --project-id <uuid> --entity-type Facility
"""

from __future__ import annotations

import argparse
import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.modules.ontology.geo.bindings import GeoBinding, geo_binding_from_config
from backend.modules.ontology.geo.writer import place_entity_type_page
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

_BATCH = 500


def _bound_types(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_type: str | None,
) -> list[tuple[uuid.UUID | None, str, GeoBinding]]:
    """Every (tenant, type name, binding) declared on Main for the project.

    Tenant is carried per row rather than taken as an argument because legacy
    projects can mix NULL-tenant and tenanted definitions, and placing with the
    wrong scope's binding would write rows the product cannot read back.
    """

    stmt = (
        select(EntityTypeDefinition)
        .where(col(EntityTypeDefinition.project_id) == project_id)
        .where(col(EntityTypeDefinition.project_branch_id).is_(None))
        .order_by(col(EntityTypeDefinition.name))
    )
    if entity_type is not None:
        stmt = stmt.where(col(EntityTypeDefinition.name) == entity_type)
    bound: list[tuple[uuid.UUID | None, str, GeoBinding]] = []
    for row in session.scalars(stmt):
        binding = geo_binding_from_config(row.geo_binding)
        if binding is not None:
            bound.append((row.tenant_id, row.name, binding))
    return bound


def _place_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    binding: GeoBinding,
) -> tuple[int, int]:
    """Place one type in committed batches. Returns (entities, rows changed).

    The pagination itself lives in ``place_entity_type_page``; this adds only
    the commit between slices, which is the whole difference between the ops
    path and the in-request one. Keeping a second keyset loop here meant a
    placement fix could land in the module and miss the path that runs over the
    largest types.

    Main scope needs no predicate of its own: this CLI never checks out a
    branch, and ``branch_scope_clause`` with no ambient branch is exactly
    ``project_branch_id IS NULL``.
    """

    seen = 0
    changed = 0
    cursor: uuid.UUID | None = None
    while True:
        page = place_entity_type_page(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_type=entity_type,
            binding=binding,
            after_id=cursor,
            limit=_BATCH,
        )
        seen += page.placed
        changed += page.changed
        session.commit()
        if page.done:
            return seen, changed
        cursor = page.next_after_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True, type=uuid.UUID)
    parser.add_argument(
        "--entity-type",
        default=None,
        help="place only this type; default places every bound type",
    )
    args = parser.parse_args()

    # The shared one-shot CLI engine: NullPool, so a backfill that runs for an
    # hour does not sit on pooled connections a live API worker needs.
    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        bound = _bound_types(session, project_id=args.project_id, entity_type=args.entity_type)
        if not bound:
            print("no geo-bound entity types in this project; nothing to place")
            return
        for tenant_id, entity_type, binding in bound:
            seen, changed = _place_type(
                session,
                project_id=args.project_id,
                tenant_id=tenant_id,
                entity_type=entity_type,
                binding=binding,
            )
            print(f"{entity_type}: {seen} entities placed (rows changed: {changed})")


if __name__ == "__main__":
    main()
