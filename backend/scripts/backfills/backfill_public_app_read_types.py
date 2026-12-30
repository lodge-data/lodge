"""Limit the links of apps published before Lodge stored the types they read.

Works out each live publication's entity types from the source of the revision it
serves, as publishing does now, and prints them. Nothing is written without
``--apply``. A publication whose app was edited since is skipped, because the
source at hand is not what the link serves; publishing it again sets its types.

    python -m backend.scripts.backfills.backfill_public_app_read_types [--apply]
"""

from __future__ import annotations

import argparse

from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from sqlmodel import Session, col, select

import backend.models  # noqa: F401 - registers every table the queries join
from backend.core.db.urls import owner_database_url
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.public_apps.service import publication_read_limit
from backend.modules.public_apps.tiles import InvalidTileManifest


def backfill(*, apply: bool) -> dict[str, int]:
    counts = {"limited": 0, "unlimited": 0, "skipped": 0}
    with Session(create_engine(owner_database_url(), poolclass=NullPool)) as session:
        rows = session.exec(
            select(PublicAppPublication, AppWorkspace)
            .join(AppWorkspace, col(AppWorkspace.id) == col(PublicAppPublication.app_workspace_id))
            .where(
                col(PublicAppPublication.revoked_at).is_(None),
                col(PublicAppPublication.read_entity_types).is_(None),
            )
        ).all()
        for publication, workspace in rows:
            label = f"{publication.id} revision {publication.revision}"
            if workspace.revision != publication.revision:
                counts["skipped"] += 1
                print(f"{label}: skipped, the app is at revision {workspace.revision}")
                continue
            try:
                limit = publication_read_limit(session, publication, workspace)
            except InvalidTileManifest as exc:
                counts["skipped"] += 1
                print(f"{label}: skipped, {exc}")
                continue
            if limit.types is None:
                counts["unlimited"] += 1
                print(f"{label}: every type, because {limit.reason}")
                continue
            counts["limited"] += 1
            print(f"{label}: {', '.join(limit.types) or 'no records'}")
            if apply:
                publication.read_entity_types = list(limit.types)
                session.add(publication)
        if apply:
            session.commit()
    print(("applied " if apply else "dry run ") + str(counts))
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    backfill(apply=parser.parse_args().apply)
