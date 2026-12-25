"""Write shadows for every native time-series property in a project.

Native observations written before shadows existed left their entities
without a scalar for colour-by, filters and facets. This walks the
project's observed (entity, property) pairs once and applies the same
shadow every new observation now writes.

Unlike the geo backfill this MAY reach into a branch: native observations
are written in the branch their entity lives in, so a branch's history is
only shadowed by running with ``--branch-id``.

Usage:
    python -m backend.scripts.backfills.backfill_native_shadows --project-id <uuid> [--branch-id <uuid>]
"""

from __future__ import annotations

import argparse
import uuid
from collections import defaultdict

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.modules.ontology.timeseries.native_shadow import apply_native_shadows
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

_BATCH = 500


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True, type=uuid.UUID)
    parser.add_argument("--branch-id", type=uuid.UUID, default=None)
    args = parser.parse_args()
    engine = create_ontology_cli_engine()
    with Session(engine) as session, selected_branch_scope(args.branch_id):
        by_property: dict[str, list[uuid.UUID]] = defaultdict(list)
        for entity_id, name in session.execute(
            select(EntityTimeSeriesObservation.entity_id, EntityTimeSeriesObservation.property_name)
            .distinct()
            .where(col(EntityTimeSeriesObservation.project_id) == args.project_id)
        ):
            by_property[name].append(entity_id)
        resynced = 0
        for name, entity_ids in sorted(by_property.items()):
            for start in range(0, len(entity_ids), _BATCH):
                entities = list(
                    session.scalars(
                        select(Entity)
                        .where(col(Entity.id).in_(tuple(entity_ids[start : start + _BATCH])))
                        .where(col(Entity.archived_at).is_(None))
                    )
                )
                resynced += apply_native_shadows(session, entities, property_names=[name])
                session.commit()
            print(f"{name}: {len(entity_ids)} entities")
        print(f"resynced={resynced}")


if __name__ == "__main__":
    main()
