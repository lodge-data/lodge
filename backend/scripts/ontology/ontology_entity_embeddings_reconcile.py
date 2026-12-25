"""Reconcile entity embeddings for every ANN contract in a project.

The proactive companion to the resolution embedding preflight, run inline for
operators working from a shell. Inside the product the same work is a queued,
cancellable job with live progress: POST /api/admin/entity-embedding-reconciles,
or the Ontology Studio ``reconcile_entity_embeddings`` control action.

Each contract's encoder comes from its own blocking config, so a project with
several ANN types is reconciled in one pass. Idempotent: unchanged entities are
skipped by rendered-text hash and archived ones are pruned.

Usage:
    PYTHONPATH=. python backend/scripts/ontology/ontology_entity_embeddings_reconcile.py \
        --project-id <uuid>
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from sqlmodel import Session

from backend.modules.ontology.identity_resolution.candidates.embedding_reconciliation import (
    reconcile_project_entity_embeddings,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        results = reconcile_project_entity_embeddings(session, project_id=args.project_id)
        session.commit()
    print(json.dumps({"project_id": str(args.project_id), "by_type": results}))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
