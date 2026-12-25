"""Fill absent source matrices from completely verified property arrays."""

from dataclasses import dataclass
from uuid import UUID

from sqlmodel import col, select

from backend.core.ontology.branch_visibility import owned_by_clause, owner_of
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesCache as Cache
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesSourceCache as Matrix
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition as Definition,
)
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef as Source
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_cache import (
    verify_normalized_timeline_source,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
    matrix_observations,
)
from backend.modules.ontology.timeseries.cache_source import identity_key


@dataclass
class TimelinePackBudget:
    """One attempt's admitted upper bounds; failures never refund consumed budget."""

    max_matrices: int
    max_cells: int
    matrices: int = 0
    cells: int = 0

    def reserve(self, cells):
        if (
            type(self.matrices) is not int
            or self.matrices < 0
            or type(self.cells) is not int
            or self.cells < 0
            or type(self.max_matrices) is not int
            or not 0 < self.max_matrices <= 4000
            or type(self.max_cells) is not int
            or not 0 < self.max_cells <= 128_000_000
            or type(cells) is not int
            or not 0 < cells <= 1_000_000
            or self.matrices + 1 > self.max_matrices
            or self.cells + cells > self.max_cells
        ):
            raise ValueError("Timeline matrix repair exceeds its admitted write budget")
        self.matrices += 1
        self.cells += cells


def verify_and_pack_timeline_source(session, *, budget, spool, check_cancel, **inputs):
    """Verify all current arrays, insert only an absent matrix, and never commit.

    Caller owns admission, lease, durable audit and final certificate gates. The
    source row lock serializes cooperating recovery attempts. A conflicting insert
    fails, never overwrites an existing matrix. No legacy/source/entity row changes.
    """
    import json

    try:
        if session.new or session.dirty or session.deleted:
            raise ValueError("Timeline packing requires a clean transaction boundary")
        evidence = verify_normalized_timeline_source(
            session, spool=spool, check_cancel=check_cancel, **inputs
        )
        if any(row["kind"] == "matrix" for row in evidence["revisions"]):
            return {**evidence, "matrix_inserted": False}
        check_cancel()
        kind = (
            "property"
            if any(r["kind"] == "property" for r in evidence["revisions"])
            else "legacy_property"
        )
        ids = [UUID(r["key"]) for r in evidence["revisions"] if r["kind"] == kind]
        caches = session.exec(select(Cache).where(col(Cache.id).in_(ids))).all()
        caches.sort(key=lambda row: row.property_name)
        source = session.get(Source, inputs["source_id"])
        definitions = session.exec(
            select(Definition)
            .where(
                Definition.mapping_id == inputs["mapping"].id,
                Definition.project_id == inputs["mapping"].project_id,
                owned_by_clause(Definition, owner_of(inputs["mapping"], session=session)),
                Definition.definition_fingerprint == inputs["expected_fingerprint"],
                Definition.tenant_id == inputs["mapping"].tenant_id,
            )
            .limit(1025)
        ).all()
        definitions.sort(key=lambda row: row.property_name)
        if not caches or len(caches) != len(definitions):
            raise ValueError("Verified property arrays are incomplete for matrix packing")
        count = len(caches[0].observed_at)
        budget.reserve(count * len(definitions))
        lanes = {}
        for kind in ("number", "string", "boolean", "datetime"):
            lanes["value_" + kind] = [
                list(getattr(row, "value_" + kind)) if row.value_type == kind else [None] * count
                for row in caches
            ]
        matrix = Matrix(
            source_ref_id=source.id,
            timestamp_column=definitions[0].timestamp_column,
            definition_fingerprint=inputs["expected_fingerprint"],
            entity_id=source.entity_id,
            mapping_id=source.mapping_id,
            tenant_id=source.tenant_id,
            source_transaction_id=inputs["expected_transaction"],
            property_names=[row.property_name for row in caches],
            value_types=[row.value_type for row in caches],
            observed_at=list(caches[0].observed_at),
            **lanes,
        )
        identity = json.dumps(
            identity_key(
                source.identity_filter, sorted(inputs["mapping"].mapping_config["identity_columns"])
            ),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        with session.begin_nested():
            session.add(matrix)
            session.flush()
            session.refresh(matrix)
            spool.compare(
                identity, matrix_observations(matrix, definitions, check_cancel=check_cancel)
            )
            check_cancel()
        return {
            **evidence,
            "matrix_inserted": True,
            "matrix_revision": matrix.updated_at.isoformat(),
        }
    except BaseException:
        spool.failed = True
        raise
