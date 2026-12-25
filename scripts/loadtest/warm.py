"""Build the summary projections a LOCAL stack has registered, in this process.

An app's projection reads are answered from a cache a worker builds
asynchronously. A local stack usually runs no worker, so those reads answer
503 "Summary projection is warming" forever. Run one pass of the scenario so
the API registers each shape, then:

    ./scripts/dev-local-env.sh -- uv run ... python -m scripts.loadtest.warm \\
        --project-id <uuid>

This is the same ``refresh_summary_shape`` the worker calls, minus the queue.
"""

from __future__ import annotations

import argparse
import uuid

from .seed import local_only


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True, type=uuid.UUID)
    args = parser.parse_args(argv)

    import backend.main  # noqa: F401  registers every SQLModel table
    from backend.app_database import session_factory, sync_database_url
    from backend.modules.ontology.timeseries.summary_projection import (
        refresh_summary_shape,
        registered_summary_shapes,
    )

    local_only(sync_database_url)
    shapes = [
        shape
        for shape in registered_summary_shapes(limit=256)
        if shape.get("project_id") == str(args.project_id)
    ]
    built = 0
    with session_factory() as session:
        for shape in shapes:
            built += int(refresh_summary_shape(session, shape))
    print(f"{len(shapes)} registered shapes for the project, {built} rebuilt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
