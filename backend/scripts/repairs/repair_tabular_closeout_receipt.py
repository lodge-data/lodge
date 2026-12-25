"""Preview or append one audited correction to a stale completed-run receipt."""

from __future__ import annotations

import argparse
import json
import uuid

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.modules.ontology.tabular_mapping.materialization.receipt_correction import (
    correct_closeout_receipt,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run-id", "receipt-id", "event-id", "project-id"):
        parser.add_argument("--" + name, type=uuid.UUID, required=True)
    tenant = parser.add_mutually_exclusive_group(required=True)
    tenant.add_argument("--tenant-id", type=uuid.UUID)
    tenant.add_argument("--legacy-null-tenant", action="store_true")
    parser.add_argument("--reason", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    engine = create_engine(settings.database_url.replace("+asyncpg", ""))
    try:
        with Session(engine) as session:
            if not args.apply:
                session.execute(text("SET TRANSACTION READ ONLY"))
            session.execute(text("SET LOCAL statement_timeout='30s'"))
            session.execute(text("SET LOCAL lock_timeout='3s'"))
            result = correct_closeout_receipt(
                session,
                run_id=args.run_id,
                receipt_id=args.receipt_id,
                event_id=args.event_id,
                tenant_id=args.tenant_id,
                project_id=args.project_id,
                reason=args.reason,
                apply=args.apply,
            )
            if args.apply:
                session.commit()
            else:
                session.rollback()
            print(json.dumps(result, sort_keys=True))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
