"""Every module that touches tabular relationship assertions has been reviewed against rule 7.

``tabular_relationship_assertions`` keeps row security off by design: it has no project
column, so a read policy would cost every project a probe per row. An assertion of a
cross-project relationship is hidden from a reader who cannot see the foreign side only
because each read below reaches it through a gate. A new module needs the same review.
"""

from __future__ import annotations

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]
_REFERENCE = re.compile(r"\btabular_relationship_assertions\b|\bTabularRelationshipAssertion\b")

GATED_RELATIONSHIP = "joins the rule-7-gated entity_relationships"
GATED_KEY = "keyed by a relationship id from a gated row"
OWNER_PATH = "worker or maintenance owner path"
CALLER_IDS = "existence-only on caller-derived ids"
NO_READ = "names the table without reading rows"

REVIEWED = {
    "api/admin_ontology/projection_runs/purge_queries.py": OWNER_PATH,
    "api/network/projection_state.py": CALLER_IDS,
    "api/public_apps/viewer_read_cache.py": NO_READ,
    "core/network/projections/evidence.py": GATED_KEY,
    "core/observability/materialization_stage_contract.py": NO_READ,
    "core/ontology/purge/core.py": OWNER_PATH,
    "core/ontology/purge/mapping_links.py": OWNER_PATH,
    "core/ontology/purge/mapping_relationships.py": OWNER_PATH,
    "core/ontology/purge/remaining_support.py": OWNER_PATH,
    "core/ontology/registry/repointing.py": OWNER_PATH,
    "core/project_branches/merge_classes.py": NO_READ,
    "models/knowledge/tabular_relationship_assertions.py": GATED_RELATIONSHIP,
    "models/registry.py": NO_READ,
    "modules/ontology/e2e_path_audit/relationships/support.py": GATED_RELATIONSHIP,
    "modules/ontology/e2e_scale/project_cleanup.py": OWNER_PATH,
    "modules/ontology/e2e_scale/storage/health.py": NO_READ,
    "modules/ontology/e2e_scale/storage/tables.py": NO_READ,
    "modules/ontology/projection/evidence_counts.py": GATED_RELATIONSHIP,
    "modules/ontology/read_models/relationship_hydration.py": GATED_RELATIONSHIP,
    "modules/ontology/relationship_contributions/assertion_cleanup_page.py": OWNER_PATH,
    "modules/ontology/relationship_contributions/cleanup.py": OWNER_PATH,
    "modules/ontology/relationship_contributions/legacy_cleanup.py": OWNER_PATH,
    "modules/ontology/relationship_contributions/scope_exists.py": GATED_RELATIONSHIP,
    "modules/ontology/relationship_contributions/service.py": GATED_KEY,
    "modules/ontology/relationship_contributions/tabular_assertions.py": GATED_RELATIONSHIP,
    "modules/ontology/tabular_mapping/materialization/inserts.py": OWNER_PATH,
    "modules/ontology/tabular_mapping/materialization/relationship_refresh.py": CALLER_IDS,
    "modules/ontology/tabular_mapping/sources/quarantine.py": OWNER_PATH,
    "modules/ontology/tabular_mapping/sources/quarantine_sql.py": OWNER_PATH,
    "modules/project_branches/merge_layered_foreign_report.py": NO_READ,
    "modules/project_branches/merge_layered_main_rows.py": OWNER_PATH,
    "modules/project_branches/merge_layered_plan.py": NO_READ,
}


def _referencing_modules() -> set[str]:
    found = set()
    for path in BACKEND.rglob("*.py"):
        relative = path.relative_to(BACKEND)
        # Tests exercise the table directly, and migrations only shape it.
        if relative.parts[0] in {"tests", "migrations"}:
            continue
        if _REFERENCE.search(path.read_text(encoding="utf-8")):
            found.add(relative.as_posix())
    return found


def test_every_assertion_reader_is_reviewed_against_rule_7() -> None:
    found = _referencing_modules()
    unreviewed = sorted(found - set(REVIEWED))
    gone = sorted(set(REVIEWED) - found)
    assert not unreviewed and not gone, (
        "tabular_relationship_assertions has row security off by design, so a new read "
        "must be reviewed against rule 7: an assertion of a cross-project relationship must "
        "stay hidden from a caller who cannot see the foreign side. Reach it by joining "
        "entity_relationships, key it by a relationship id from a gated row, run it on the "
        "worker's owner connection, or read only existence of ids the caller derived, then "
        f"add the module to REVIEWED. Unreviewed: {unreviewed}. No longer referencing: {gone}."
    )
