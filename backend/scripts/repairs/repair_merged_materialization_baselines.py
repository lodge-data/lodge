"""Carry a merged branch's mapping materialization state to Main (dry run by default).

Why: a layered merge before ``merge_mapping_runs`` promoted each branch-created
tabular mapping to Main but left its materialization runs labelled with the
branch and bumped the mapping's ``updated_at``. Main therefore saw no
certified baseline, and every scheduled refresh ran a full re-materialization
(``input_delta.reason = no_certified_baseline``), which failed and was retried.
Merges now do this in the flip; this script repairs a branch merged before.

Scope: one merged branch (a ``project_main_members`` row in state ``member``);
every tabular mapping the branch created and the merge promoted, read from the
member's change ledger. Copy-on-write mapping edits are listed and left alone:
the branch copy's runs and output are keyed by the copy's id, so Main's mapping
cannot use them and its next run is full.

What ``--apply`` writes, per mapping, in one transaction holding the same
advisory lock that queues a run of that mapping (refused while a run of it is
queued, running or stalled):

1. ``tabular_ontology_materialization_runs`` and
   ``tabular_ontology_property_index_runs``: every row of the mapping labelled
   with the branch gets ``project_branch_id = NULL``. Nothing else changes; the
   run history now belongs to Main, as a merge writes it today.
2. ``tabular_ontology_mappings.updated_at`` goes back to a time at or before the
   branch's last certified run, only when the plan proves that run used the
   mapping's current content, and only if ``updated_at`` still holds the value
   planned (a mapping edited meanwhile is refused). Evidence, first that holds:
   ``dependent_run_pin`` (the exact value another promoted mapping's certified
   run recorded after this mapping's final commit), ``commit_entry_before_run``
   (the merged commit recorded this content before the run started), or
   ``coverage_certificate`` (the run's typed-coverage certificate hashes the
   current mapping config and schema; restored to the run's start). A mapping
   edited on Main after the merge is never restored.
3. Failed or cancelled attempts after that run (the branch's, and Main's full
   runs since the merge) get ``execution_options.superseded_attempt``, only
   when none of them wrote output: no contribution, property provenance,
   projected entity or committed output batch references them. Such an attempt
   then no longer invalidates the baseline. An attempt that wrote output is
   left alone and the mapping stays on a full next run.

Steps 2 and 3 are skipped for a mapping whose next run cannot be certified;
step 1 always applies. Each mapping prints one JSON line: ``next_run`` is
``current`` (skipped as current), ``incremental`` (source advanced),
``full`` (with ``reasons``) or ``main_baseline`` (Main already completed its own
run). Undo, per mapping: relabel the listed runs back to the branch, restore
``updated_at_observed``, and remove ``superseded_attempt`` from the listed runs.

Usage:
    python -m backend.scripts.repairs.repair_merged_materialization_baselines \\
        --branch-id <merged branch uuid> [--mapping-id <uuid> ...] [--apply]
"""

from __future__ import annotations

import argparse
import json
import uuid
from collections import Counter

from sqlmodel import Session

from backend.modules.project_branches.merged_mapping_state_repair import (
    apply_repair,
    plan_repairs,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--branch-id", required=True, type=uuid.UUID)
    parser.add_argument("--mapping-id", action="append", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true", help="write; default is a dry run")
    args = parser.parse_args()

    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        repairs, copies = plan_repairs(
            session, args.branch_id, only=set(args.mapping_id) if args.mapping_id else None
        )
        session.rollback()
        for mapping_id in copies:
            print(json.dumps({"mapping_id": str(mapping_id), "outcome": "copy_on_write_skipped"}))
        for repair in repairs:
            line = repair.as_dict()
            if args.apply:
                line["written"] = apply_repair(session, args.branch_id, repair)
                session.commit()
            print(json.dumps(line), flush=True)
    summary = Counter(repair.next_run for repair in repairs)
    print(
        json.dumps(
            {
                "mode": "apply" if args.apply else "dry_run",
                "branch_id": str(args.branch_id),
                "mappings": len(repairs),
                "copy_on_write_skipped": len(copies),
                "next_run": dict(summary),
            }
        )
    )


if __name__ == "__main__":
    main()
