"""Preview or apply an exact, audited Main-ontology identity consolidation."""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.stable_identity_consolidation import (
    apply_stable_identity_consolidation,
    plan_stable_identity_consolidation,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if args.apply and args.actor_id is None:
        print(json.dumps({"status": "error", "error": "--actor-id is required with --apply"}))
        return 2
    with Session(create_ontology_cli_engine()) as session:
        project = session.get(Project, args.project_id)
        if project is None:
            print(json.dumps({"status": "error", "error": "project not found"}))
            return 2
        plan = plan_stable_identity_consolidation(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type=args.entity_type,
            identity_property=args.identity_property,
            keeper_mapping_id=args.keeper_mapping_id,
            duplicate_mapping_ids=args.duplicate_mapping_id,
            expected_identity_count=args.expected_identity_count,
            expected_duplicate_entity_count=args.expected_duplicate_entity_count,
        )
        payload: dict[str, object] = {"status": "preview", "plan": plan.payload()}
        if args.apply:
            result = apply_stable_identity_consolidation(
                session,
                plan=plan,
                tenant_id=project.tenant_id,
                actor_id=args.actor_id,
                note=args.note,
            )
            session.commit()
            payload = {"status": "completed", "plan": plan.payload(), "result": result}
    print(json.dumps(payload, default=str))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--entity-type", required=True)
    parser.add_argument("--identity-property", required=True)
    parser.add_argument("--keeper-mapping-id", type=uuid.UUID, required=True)
    parser.add_argument(
        "--duplicate-mapping-id",
        type=uuid.UUID,
        action="append",
        required=True,
    )
    parser.add_argument("--expected-identity-count", type=int, required=True)
    parser.add_argument("--expected-duplicate-entity-count", type=int, required=True)
    parser.add_argument("--actor-id", type=uuid.UUID)
    parser.add_argument(
        "--note",
        default="Repair branch materialization scope leakage by stable identity",
    )
    parser.add_argument("--apply", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
