"""Analyze or repair application-caused audit-chain mutations."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from backend.app_database import session_factory
from backend.core.ops.audit_chain_maintenance import (
    analyze_known_mutations,
    repair_known_mutations,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("analyze", help="print a complete read-only classification")
    repair = subcommands.add_parser(
        "repair",
        help="repair only when every divergence matches a known application mutation",
    )
    repair.add_argument(
        "--evidence-path",
        type=Path,
        required=True,
        help="new mode-0600 JSON evidence file; existing paths are refused",
    )
    repair.add_argument(
        "--accept-tenant-purge",
        action="append",
        default=[],
        metavar="TENANT_ID",
        help=(
            "tenant id from analyze's purge_deletions, confirmed against signup and "
            "billing records; repeat once per purge"
        ),
    )
    args = parser.parse_args()

    with session_factory() as session:
        if args.command == "analyze":
            print(json.dumps(analyze_known_mutations(session).as_dict(), indent=2))
            return 0
        result = repair_known_mutations(
            session,
            evidence_path=args.evidence_path,
            accepted_tenant_purges=frozenset(args.accept_tenant_purge),
        )
        print(json.dumps(asdict(result), indent=2))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
