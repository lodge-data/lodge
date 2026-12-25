"""Inspect or settle a usage reservation using operator-verified evidence."""

from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("admission_id", type=uuid.UUID)
    parser.add_argument("--tenant", required=True, help="Tenant UUID, or deployment")
    parser.add_argument(
        "--apply", action="store_true", help="Commit observed usage and audit evidence"
    )
    parser.add_argument(
        "--release-stopped-worker-slot",
        action="store_true",
        help="Release a proven-stopped worker slot while leaving its usage unsettled",
    )
    parser.add_argument("--operator", help="Operator email recorded in the audit trail")
    parser.add_argument(
        "--evidence-file", type=Path, help="Full evidence establishing final consumption"
    )
    parser.add_argument(
        "--actual", type=int, help="Actual resource quantity; use --usage-file for AI"
    )
    parser.add_argument(
        "--usage-file", type=Path, help="Complete provider usage JSON for an AI call"
    )
    args = parser.parse_args()
    tenant_id = None if args.tenant == "deployment" else uuid.UUID(args.tenant)

    from sqlmodel import select

    from backend.app_database import session_factory as get_session
    from backend.models.usage.admissions import UsageAdmission
    from backend.modules.metering.reconcile import reconcile, release_stopped_worker_slot

    with get_session() as session:
        row = session.exec(
            select(UsageAdmission).where(
                UsageAdmission.id == args.admission_id, UsageAdmission.tenant_id == tenant_id
            )
        ).one()
        if args.apply:
            if not args.operator or not args.evidence_file:
                parser.error("--apply requires --operator and --evidence-file")
            if args.release_stopped_worker_slot:
                if args.actual is not None or args.usage_file is not None:
                    parser.error("slot release does not settle usage")
                row = release_stopped_worker_slot(
                    session,
                    tenant_id=tenant_id,
                    admission_id=args.admission_id,
                    operator=args.operator,
                    evidence=args.evidence_file.read_text(),
                )
            else:
                row = reconcile(
                    session,
                    tenant_id=tenant_id,
                    admission_id=args.admission_id,
                    operator=args.operator,
                    evidence=args.evidence_file.read_text(),
                    actual=args.actual,
                    usage=json.loads(args.usage_file.read_text()) if args.usage_file else None,
                )
        elif args.release_stopped_worker_slot:
            parser.error("--release-stopped-worker-slot requires --apply")
        session.refresh(row)
        print(json.dumps(row.model_dump(mode="json"), indent=2))


if __name__ == "__main__":
    main()
