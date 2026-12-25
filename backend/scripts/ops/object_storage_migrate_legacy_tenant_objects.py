"""Audit or migrate legacy flat object-storage blobs into tenant-scoped storage.

Dry run unless ``--apply`` is given. Covers every category whose objects are
referenced by live database rows: tenant logos, workspace thumbnails, asset
avatars, files (current blobs and earlier revisions), and DataTable blobs.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.core.db.session import set_control_session_factory
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.legacy_tenant_migration import (
    LEGACY_OBJECT_CATEGORIES,
    migrate_legacy_object_list,
    unmetered_migration_storage,
)
from backend.modules.object_storage.legacy_tenant_references import referenced_legacy_objects


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if args.concurrency < 1:
        raise SystemExit("--concurrency must be at least 1")
    engine = create_engine(
        settings.database_url.replace("+asyncpg", ""),
        pool_pre_ping=True,
        # Each parallel copy may hold a capacity-admission control session.
        pool_size=args.concurrency,
    )
    # Storage-capacity admission on each copy opens control sessions.
    set_control_session_factory(lambda: Session(engine))
    try:
        # The ownership session closes before any blob I/O so a long copy
        # never holds a pooled connection or an open read snapshot.
        with Session(engine) as session:
            session.execute(text(f"SET statement_timeout = {max(0, args.statement_timeout_ms)}"))
            objects = referenced_legacy_objects(
                session,
                categories=args.category or LEGACY_OBJECT_CATEGORIES,
                project_id=args.project_id,
            )
        payload = migrate_legacy_object_list(
            objects,
            backend=unmetered_migration_storage(get_object_storage()),
            apply=args.apply,
            max_details=max(0, args.max_details),
            concurrency=args.concurrency,
        )
    finally:
        engine.dispose()
    print(
        json.dumps(
            payload, separators=(",", ":") if args.json else None, indent=None if args.json else 2
        )
    )
    failed = payload["failed"] or payload["rejected"]
    return 2 if failed or (args.strict and payload["missing_both"]) else 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--category",
        action="append",
        choices=LEGACY_OBJECT_CATEGORIES,
        help="Limit the run to one category; repeat for several. Default: all.",
    )
    parser.add_argument(
        "--project-id",
        type=uuid.UUID,
        default=None,
        help="Limit project-owned categories to one project (tenant logos are skipped).",
    )
    parser.add_argument("--apply", action="store_true", help="Copy objects; default is a dry run.")
    parser.add_argument(
        "--strict", action="store_true", help="Exit 2 when a referenced object exists nowhere."
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=16,
        help="Objects checked or copied in parallel (storage round-trips dominate).",
    )
    parser.add_argument("--max-details", type=int, default=100)
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
