"""Reclassify a project's entities into the most specific subtype of a parent.

Point it at any project and any parent type in that project's DAG; the
classification is driven entirely by the operator's own subtype definitions
(name + type_aliases + description), never hardcoded keywords. See
:mod:`backend.modules.ontology.reclassify` for the matching tiers, tie-break
rule, provenance/reversal, and missing-subtype safety.

Usage:
    # dry-run (default): print the plan + full JSON diff, write nothing
    python -m backend.scripts.ontology.reclassify_entities \\
        --project <uuid> --parent organization --check

    # also write the full machine-readable diff to a file
    python -m backend.scripts.ontology.reclassify_entities \\
        --project <uuid> --parent organization --check --report diff.json

    # apply the reclassification, atomically
    python -m backend.scripts.ontology.reclassify_entities \\
        --project <uuid> --parent organization --apply

    # print / apply the inverse (revert stamped rows for this parent)
    python -m backend.scripts.ontology.reclassify_entities \\
        --project <uuid> --parent organization --down --check
    python -m backend.scripts.ontology.reclassify_entities \\
        --project <uuid> --parent organization --down --apply
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.reclassify import ReclassifyPlan, reclassify
from backend.modules.ontology.reclassify.service import SAMPLE_LIMIT
from backend.modules.ontology.vocabulary_resolution import (
    project_type_embedding_context,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def _print_human_summary(plan: ReclassifyPlan) -> None:
    report = plan.report()
    lines = [
        f"# reclassify_entities ({report['direction']}, "
        f"{'APPLIED' if report['applied'] else 'dry-run'})",
        f"project: {report['project_id']}  parent: {report['parent_type']}",
    ]
    if plan.direction == "forward":
        lines.append(
            "scanned: "
            + " ".join(f"{name}={count}" for name, count in sorted(report["scanned"].items()))
        )
        lines.append(f"live subtypes: {report['live_subtypes']}")
        if report["deprecated_subtypes"]:
            lines.append(
                f"WARNING deprecated subtypes (matches here are skipped): "
                f"{report['deprecated_subtypes']}"
            )
        lines.append("classified -> subtype (count):")
        for name, count in sorted(report["classified_counts"].items()):
            lines.append(f"  {name:<24} {count:>6}")
        lines.append(f"by signal: {report['classified_counts_by_signal']}")
        lines.append(f"stayed (no signal): {report['stayed_counts']}")
        lines.append(f"already correct (no-op): {report['already_correct']}")
        lines.append(f"ambiguous (flagged, left as-is): {report['ambiguous_count']}")
        if report["skipped_counts"]:
            lines.append(f"skipped (deprecated target): {report['skipped_counts']}")
        lines.append(f"samples (<={SAMPLE_LIMIT} per subtype):")
        for name in sorted(report["samples"]):
            for sample in report["samples"][name]:
                lines.append(
                    f"  [{name}] {sample['name']!r} <- {sample['from_type']} "
                    f"(signal: {sample.get('signal', 'n/a')})"
                )
        for ambiguous in report["ambiguous_samples"]:
            lines.append(
                f"  [ambiguous] {ambiguous['name']!r} <- {ambiguous['from_type']} "
                f"(between: {ambiguous['ambiguous_between']})"
            )
        for skip in report["skip_samples"]:
            lines.append(
                f"  [skip] {skip['name']!r} <- {skip['from_type']} "
                f"(would be {skip['would_be_type']}: {skip['reason']})"
            )
    else:
        lines.append(f"reverts (stamped rows -> prior type): {report['change_count']}")
        if report["skips"]:
            lines.append(f"skipped (unusable marker): {len(report['skips'])}")
        for change in report["changes"][:SAMPLE_LIMIT]:
            lines.append(
                f"  {change['name']!r}: {change['from_type']} -> {change['to_type']}"
            )
    print("\n".join(lines), file=sys.stderr)


def _run(session: Session, args: argparse.Namespace) -> dict[str, Any] | None:
    project = session.get(Project, args.project)
    if project is None:
        print(f"project {args.project} not found", file=sys.stderr)
        return None

    apply = args.apply and not args.check
    # The forward pass reuses the vocabulary layer's embedding fallback (same
    # encoder + cache). ``None`` when the project configures no encoder -- the
    # matcher then runs exact-only, its pre-embedding behavior.
    embedding = None
    if not args.down:
        embedding = project_type_embedding_context(
            session, tenant_id=project.tenant_id, project_id=project.id
        )
    plan = reclassify(
        session,
        project,
        args.parent,
        down=args.down,
        apply=apply,
        embedding=embedding,
    )
    if apply:
        session.commit()
    _print_human_summary(plan)
    return plan.report()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project",
        type=uuid.UUID,
        required=True,
        help="Project UUID whose entities to reclassify.",
    )
    parser.add_argument(
        "--parent",
        required=True,
        help="Parent entity type in the DAG whose subtypes classify its entities.",
    )
    parser.add_argument(
        "--down",
        action="store_true",
        help="Revert marker-stamped rows for this parent to their prior type.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write changes (atomically). Without it the run is a dry-run.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Force dry-run: print the plan and write nothing (default).",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Also write the full machine-readable JSON diff to this file.",
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    # Register every model so the Entity flush can resolve all FK targets
    # (asset_materializations, ontology_projection_runs, ...) that a standalone
    # entrypoint would otherwise not have imported into SQLModel.metadata.
    import backend.models.registry as registry

    registry.register_models()

    with Session(create_ontology_cli_engine()) as session:
        report = _run(session, args)
        if report is None:
            return 1
        if args.report is not None:
            args.report.write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
