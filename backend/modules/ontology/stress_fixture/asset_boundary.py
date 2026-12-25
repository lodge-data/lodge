"""Asset-boundary resolution lane: duplicate rows through real tabular projection.

The SQL fixture lanes insert entities directly, shortcutting the production
asset boundary. This lane ingests a real DataTable whose rows are duplicate
person records (same hard identifier, varying or fully disjoint names),
projects them through ``materialize_tabular_ontology_mapping`` — the same
code path real DataTable assets use — and leaves the merging to contract
resolution, so recall is proven on real-path entities end to end.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import pandas as pd
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.progress import (
    ScaleProgressCallback,
    emit_progress,
)
from backend.modules.ontology.stress_fixture.lanes import (
    create_lane_mapping,
    create_stress_dataframe_table,
    materialize_lane_mapping,
)
from backend.modules.ontology.stress_fixture.semantic.frames import stress_orcid

_LANE_SOURCE = "ontology_stress_fixture.asset_boundary"

STRESS_ASSET_PERSON = "stress_asset_person"

# Keeps lane ORCID values disjoint from the SQL and semantic author lanes,
# which derive theirs directly from small group indexes.
_ORCID_INDEX_OFFSET = 50_000_000

_PSEUDONYM_NAME_STEMS = (
    "Onyx Meridian",
    "Pearl Hollis",
    "Quartz Ember",
    "Rune Calloway",
    "Sage Winslow",
)


def asset_boundary_fixture_enabled(config: Any) -> bool:
    return int(getattr(config, "asset_boundary_person_groups", 0) or 0) > 0


def asset_boundary_expected_active_count(config: Any) -> int:
    if not asset_boundary_fixture_enabled(config):
        return 0
    return int(config.asset_boundary_person_groups)


def person_record_name(*, group: int, variant: int, pseudonym: bool) -> str:
    if pseudonym:
        stem = _PSEUDONYM_NAME_STEMS[(variant - 1) % len(_PSEUDONYM_NAME_STEMS)]
        encoded = str(group * 10 + variant).zfill(10).translate(
            str.maketrans("0123456789", "uvwxyzabcd")
        )
        return f"{stem} {encoded}"
    if variant == 1:
        return f"Asset Person {group:08d}"
    return f"A. Person {group:08d} variant {variant}"


def person_rows_dataframe(
    *,
    person_groups: int,
    person_duplicates: int,
    pseudonym_groups: int,
) -> pd.DataFrame:
    zero_based = pd.RangeIndex(start=0, stop=person_groups * person_duplicates, step=1)
    groups = (zero_based // person_duplicates) + 1
    variants = (zero_based % person_duplicates) + 1
    pseudonyms = groups <= pseudonym_groups
    return pd.DataFrame(
        {
            "record_id": [
                f"asset-person-{group}-{variant}"
                for group, variant in zip(groups, variants, strict=True)
            ],
            "display_name": [
                person_record_name(group=group, variant=variant, pseudonym=pseudonym)
                for group, variant, pseudonym in zip(
                    groups, variants, pseudonyms, strict=True
                )
            ],
            "orcid": groups.map(lambda group: stress_orcid(_ORCID_INDEX_OFFSET + group)),
            "person_group": groups,
            "variant_index": variants,
            "pseudonym_group": [
                "true" if pseudonym else "false" for pseudonym in pseudonyms
            ],
        }
    )


def person_mapping_config() -> dict[str, Any]:
    return {
        "entity_type": STRESS_ASSET_PERSON,
        "display_name": "Stress Asset Person",
        "identity_columns": ["record_id"],
        "name_column": "display_name",
        "property_provenance_mode": "row",
        "property_mappings": [
            {"property": "orcid", "column": "orcid", "type": "string"},
            {"property": "person_group", "column": "person_group", "type": "number"},
            {"property": "variant_index", "column": "variant_index", "type": "number"},
            {"property": "pseudonym_group", "column": "pseudonym_group", "type": "string"},
        ],
        "relationship_mappings": [],
        "semantic_fact_lifts": [],
        "identity_resolution": {
            "strategy": RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            "identifier_claims": [
                {"namespace": "orcid", "column": "orcid", "role": "entity_unique"}
            ],
        },
    }


def materialize_asset_boundary_lane(
    session: Session,
    *,
    project: Project,
    config: Any,
    progress_callback: ScaleProgressCallback | None = None,
) -> dict[str, Any]:
    """Project duplicate person records through the real tabular asset path."""

    if not asset_boundary_fixture_enabled(config):
        return {"enabled": False, "person_groups": 0}

    person_groups = int(config.asset_boundary_person_groups)
    person_duplicates = int(config.asset_boundary_person_duplicates)
    pseudonym_groups = int(config.asset_boundary_pseudonym_groups)
    batch_key = uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"lodge:ontology-stress-fixture:asset-boundary:{project.id}:{config.batch_tag}",
    ).hex[:8]
    started_at = time.perf_counter()
    stage_timings_sec: dict[str, float] = {}
    emit_progress(
        progress_callback,
        stage="asset_boundary",
        status="started",
        person_groups=person_groups,
        person_duplicates=person_duplicates,
        pseudonym_groups=pseudonym_groups,
    )

    stage_started = time.perf_counter()
    datatable = create_stress_dataframe_table(
        session,
        project=project,
        display_name=f"stress_ab_{batch_key}_persons",
        source=_LANE_SOURCE,
        source_path=f"ontology_stress_fixture/{config.batch_tag}/asset_boundary/persons",
        pk_columns=["record_id"],
        df=person_rows_dataframe(
            person_groups=person_groups,
            person_duplicates=person_duplicates,
            pseudonym_groups=pseudonym_groups,
        ),
    )
    stage_timings_sec["create_person_table"] = _elapsed_sec(stage_started)

    stage_started = time.perf_counter()
    mapping = create_lane_mapping(
        session,
        project=project,
        datatable=datatable,
        name="Stress asset-boundary person mapping",
        config=person_mapping_config(),
    )
    stage_timings_sec["create_person_mapping"] = _elapsed_sec(stage_started)

    stage_started = time.perf_counter()
    run = materialize_lane_mapping(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=project.tenant_id,
        source=_LANE_SOURCE,
        failure_label="asset-boundary stress",
    )
    stage_timings_sec["materialize_person_mapping"] = _elapsed_sec(stage_started)
    session.flush()
    stage_timings_sec["total"] = _elapsed_sec(started_at)
    emit_progress(
        progress_callback,
        stage="asset_boundary",
        status="completed",
        duration_sec=stage_timings_sec["total"],
        person_groups=person_groups,
        row_count=run.row_count,
        entity_count=run.entity_count,
    )
    return {
        "enabled": True,
        "person_groups": person_groups,
        "person_duplicates": person_duplicates,
        "pseudonym_groups": pseudonym_groups,
        "datatable_id": str(datatable.id),
        "mapping_id": str(mapping.id),
        "materialization_run": {
            "id": str(run.id),
            "status": run.status,
            "row_count": run.row_count,
            "entity_count": run.entity_count,
            "failed_row_count": run.failed_row_count,
        },
        "stage_timings_sec": stage_timings_sec,
    }


def _elapsed_sec(started_at: float) -> float:
    return round(time.perf_counter() - started_at, 3)


__all__ = [
    "STRESS_ASSET_PERSON",
    "asset_boundary_expected_active_count",
    "asset_boundary_fixture_enabled",
    "materialize_asset_boundary_lane",
    "person_mapping_config",
    "person_record_name",
    "person_rows_dataframe",
]
