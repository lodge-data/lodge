"""Rebuild a project's entity layer from its inputs and diff it against live state (G3).

Read-only: the whole run is one ``SET TRANSACTION READ ONLY`` transaction that is
rolled back, so no statement can write. The report holds entity ids, field names
and per-run keyed digests, never a stored value, so it does not disclose a
restricted value to whoever reads it. ``--actor-email`` names the operator the
run acts as: row policies show it exactly what that person may read, so the
comparison covers the project only as far as they can see it. ``--tenant-id``
defaults to the operator's tenant.
Exit code: 0 rebuild equals live, 1 mismatches, 2 unusable arguments.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from backend.modules.ontology.rebuild_compare.report import ORIGIN_UNVERIFIABLE, Report
from backend.modules.ontology.rebuild_compare.scan import (
    DEFAULT_BATCH,
    begin_read_only,
    rebuild_compare,
)
from backend.scripts.ontology.ontology_cli_db import (
    create_ontology_cli_engine,
    operator_by_email,
    operator_scope,
)


def render(report: Report) -> str:
    lines = [
        f"project {report.project_id}: {report.entities_scanned} entities, "
        f"{report.decisions_checked} decisions, {len(report.mismatches)} mismatches",
        f"origins: {dict(report.origins)}",
    ]
    lines += [
        f"{m.entity_id}\t{m.field}\t{m.kind}\tlive={m.live}\trebuilt={m.rebuilt}"
        for m in report.mismatches
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument(
        "--actor-email",
        required=True,
        help="the operator the run acts as; it reads only what they may read",
    )
    parser.add_argument("--tenant-id", type=uuid.UUID, default=None)
    parser.add_argument(
        "--branch-id",
        type=uuid.UUID,
        default=None,
        help="compare this branch plus the Main rows it did not fork, instead of Main",
    )
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--strict-origin",
        action="store_true",
        help="also fail when entities have no ledger or contribution to rebuild from",
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    engine = create_ontology_cli_engine()
    actor = operator_by_email(engine, args.actor_email, parser)
    tenant_id = args.tenant_id if args.tenant_id is not None else actor.tenant_id
    with operator_scope(actor, tenant_id), engine.connect() as connection:
        transaction = connection.begin()
        try:
            begin_read_only(connection, tenant_id)
            report = rebuild_compare(
                connection, args.project_id, batch_size=args.batch_size, branch_id=args.branch_id
            )
        finally:
            transaction.rollback()
    print(json.dumps(report.as_dict(), indent=2) if args.json else render(report))
    unverifiable = report.origins[ORIGIN_UNVERIFIABLE]
    if report.mismatches or (args.strict_origin and unverifiable):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
