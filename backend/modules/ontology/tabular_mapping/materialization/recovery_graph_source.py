"""Disk-bounded canonical relationship observations from one immutable source read."""

import hashlib
import json
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.modules.ontology.tabular_mapping.common import _json_safe
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key_with_datatable_prefix,
)
from backend.modules.ontology.tabular_mapping.materialization.latest_relationship_rows import (
    latest_row_order_key,
    single_valued_ordinals,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_batch_lookup import (
    _batch_lookup,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    iter_bounded_source_batches,
)
from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
    reserve_scratch,
)
from backend.modules.ontology.tabular_mapping.materialization.target_identity_types import (
    coerce_target_identity,
)
from backend.modules.ontology.tabular_mapping.valid_time import (
    relationship_declares_interval,
    relationship_interval_columns,
    relationship_valid_interval,
    time_series_edge_interval,
)

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _micros(value):
    delta = value - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


class SourceRelationshipGraph:
    """Exact source pairs; consumers must separately prove missing-target claims."""

    def __init__(self, db, check_cancel, kinds):
        self.db, self.check_cancel = db, check_cancel
        self.kinds = kinds
        self.kind_ids = {kind: index for index, kind in enumerate(kinds)}

    def match_page(self, observations):
        """Return expected intervals for bounded, already provenance-verified edges."""
        if not 1 <= len(observations) <= 2000:
            raise ValueError("Source graph comparison requires a bounded nonempty page")
        result = []
        for row in observations:
            self.check_cancel()
            key = (
                bytes.fromhex(row["source"]["row_key"]),
                self.kind_ids.get(row["relationship_type"]),
                bytes.fromhex(row["target"]["row_key"]),
            )
            found = self.db.execute(
                "SELECT low,high,seen FROM observations WHERE source=? AND kind=? AND target=?",
                key,
            ).fetchone()
            if found is None or found[2]:
                raise ValueError("Relationship is absent from source or repeated in current output")
            result.append(tuple(_EPOCH + timedelta(microseconds=value) for value in found[:2]))
            self.db.execute(
                "UPDATE observations SET seen=1 WHERE source=? AND kind=? AND target=?", key
            )
        self.db.commit()
        return result

    def remaining(self, *, page_size=2000):
        """Unmatched pairs are not automatically unresolved; callers must prove that."""
        if type(page_size) is not int or not 1 <= page_size <= 2000:
            raise ValueError("Unmatched source observations require bounded pages")
        cursor = self.db.execute(
            "SELECT source,kind,target,unresolved FROM observations WHERE seen=0 "
            "ORDER BY source,kind,target"
        )
        while rows := cursor.fetchmany(page_size):
            self.check_cancel()
            yield [
                dict(
                    source=source.hex(),
                    kind=self.kinds[kind],
                    target=target.hex(),
                    unresolved=key.hex(),
                )
                for source, kind, target, key in rows
            ]

    def source_keys(self):
        cursor = self.db.execute("SELECT key FROM sources ORDER BY key")
        while rows := cursor.fetchmany(2000):
            self.check_cancel()
            yield from (row[0].hex() for row in rows)

    def ordered_source_pages(self, *, page_size=128):
        """Return first-seen identity order from the completely consumed source."""
        if type(page_size) is not int or not 1 <= page_size <= 128:
            raise ValueError("Source identity order requires bounded pages")
        cursor = self.db.execute("SELECT key FROM sources ORDER BY first_row")
        ordinal = 0
        while rows := cursor.fetchmany(page_size):
            self.check_cancel()
            yield [(ordinal + offset, row[0].hex()) for offset, row in enumerate(rows)]
            ordinal += len(rows)

    def counts(self):
        self.check_cancel()
        total, matched = self.db.execute(
            "SELECT count(*),coalesce(sum(seen),0) FROM observations"
        ).fetchone()
        return {"pairs": total, "matched": matched, "unmatched": total - matched}


def _definition(mapping, validation, resolved):
    from backend.modules.ontology.tabular_mapping.materialization.recovery_relationships import (
        _direct_targets,
    )

    _direct_targets(mapping, resolved)
    if (
        validation.aggregation != "time_series"
        or validation.row_filter
        or validation.allow_blank_identity_values
        or mapping.mapping_config.get("allow_blank_identity_values", False)
        or mapping.mapping_config.get("time_series_properties", [])
        != validation.time_series_properties
        or mapping.mapping_config.get("row_filter")
        or mapping.mapping_config.get("aggregation") != "time_series"
        or mapping.mapping_config.get("identity_columns") != validation.identity_columns
        or not 1 <= len(resolved) <= 16
        or len({item.relationship["relationship_type"] for item in resolved}) != len(resolved)
    ):
        raise ValueError("Source graph recovery requires unfiltered direct timeline relationships")
    columns = list(validation.identity_columns)
    for item in resolved:
        rel = item.relationship
        if (
            rel not in validation.relationship_mappings
            or item.join_targets is not None
            or rel.get("join_table_id")
            or rel.get("source_value_format", "scalar") != "scalar"
            or rel.get("unresolved_target_policy", "skip") != "skip"
            or rel.get("valid_time_mode") == "undated"
            or not rel["source_columns"]
            or len(rel["source_columns"]) != len(rel["target_identity_columns"])
        ):
            raise ValueError("Source graph recovery cannot certify this relationship definition")
        columns.extend(rel["source_columns"])
        columns.extend(relationship_interval_columns(rel))
    if validation.time_series_timestamp_column:
        columns.append(validation.time_series_timestamp_column)
    return list(dict.fromkeys(columns))


@contextmanager
def source_relationship_graph(
    session,
    *,
    mapping,
    table,
    validation,
    resolved,
    transaction_id,
    check_cancel,
    audit,
    limits,
    scratch_bytes=1024 * 1024 * 1024,
    progress_callback=None,
):
    """Build exact pairs and interval unions, without writes to the production DB.

    The temporary graph is only an input to the recovery verifier. Matching graph
    edges, unresolved ledgers/target absence, entity coverage and final input
    fences are required before any materialization can claim completion.
    """
    audit.clear()
    audit.update(complete=False, source={})
    if (mapping.datatable_id, mapping.project_id, mapping.tenant_id) != (
        table.id,
        table.project_id,
        table.tenant_id,
    ) or mapping.status != "active":
        raise ValueError("Recovery source graph is outside its active mapping scope")
    columns = _definition(mapping, validation, resolved)
    single_kinds = frozenset(
        resolved[ordinal].relationship["relationship_type"]
        for ordinal in single_valued_ordinals(
            session,
            project_id=mapping.project_id,
            tenant_id=mapping.tenant_id,
            validation=validation,
            resolved=resolved,
        )
    )
    if type(scratch_bytes) is not int or not 1024 * 1024 <= scratch_bytes <= 2 * 1024**3:
        raise ValueError("Recovery graph requires a bounded scratch reservation")
    with tempfile.TemporaryDirectory(prefix="lodge-recovery-graph-") as temporary:
        root = Path(temporary)
        reservation = reserve_scratch(
            root.parent,
            scratch=root,
            desired_bytes=scratch_bytes,
            minimum_bytes=scratch_bytes,
            free_reserve_bytes=256 * 1024 * 1024,
        )
        try:
            from backend.modules.ontology.tabular_mapping.materialization import (
                recovery_graph_spool,
            )

            batches = iter_bounded_source_batches(
                session,
                table=table,
                transaction_id=transaction_id,
                columns=columns,
                check_cancel=check_cancel,
                audit=audit["source"],
                limits=limits,
                local_file=root / "source.parquet",
                max_local_bytes=min(64 * 1024 * 1024, scratch_bytes // 4),
            )
            with recovery_graph_spool.staged_relationship_graph(
                batches,
                mapping=mapping,
                table=table,
                validation=validation,
                resolved=resolved,
                single_kinds=single_kinds,
                root=root,
                max_graph_bytes=scratch_bytes * 3 // 4,
                max_rows=limits.decoded_rows,
                check_cancel=check_cancel,
                source_complete=lambda: audit["source"].get("complete", False),
                progress_callback=progress_callback,
                rows_total=lambda: audit["source"].get("rows_total"),
            ) as graph:
                audit.update(graph.counts(), complete=True)
                yield graph
        finally:
            reservation.release()


def _observations(
    table, validation, resolved, batch, *, single_kinds=frozenset(), candidates=None, first_row=0
):
    """Fold one batch's pairs; single-valued kinds go to ``candidates`` row by row.

    A single-valued kind keeps only the latest row per (source, interval), so
    its rows cannot be folded until the whole source has been read.
    """
    sources, observations = {}, {}
    source_prefix = '{"datatable_id":' + json.dumps(str(table.id)) + ',"identity":'
    source_key = _batch_lookup(
        batch,
        validation.identity_columns,
        lambda row: _row_key_with_datatable_prefix(
            source_prefix, _identity_values(row, validation.identity_columns)
        ),
    )
    definitions = []
    for item in resolved:
        rel = item.relationship

        target_prefix = (
            '{"datatable_id":' + json.dumps(str(item.target_mapping.datatable_id)) + ',"identity":'
        )
        kind_json = json.dumps(rel["relationship_type"], separators=(",", ":"))

        def target(row, item=item, rel=rel, prefix=target_prefix, kind_json=kind_json):
            identity = coerce_target_identity(
                dict(zip(rel["target_identity_columns"], (row[k] for k in rel["source_columns"]))),
                item.target_identity_types,
            )
            if identity is None:
                raise ValueError("Recovery source has a lossy target identity conversion")
            if any(value in (None, "") for value in identity.values()):
                return None
            target_json = json.dumps(
                {str(key): _json_safe(value) for key, value in identity.items()},
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
            # _json_hash sorts the unresolved ledger keys as row_key,target,type.
            # Encode the constant target/type tail once per cached endpoint.
            tail = ',"target":' + target_json + ',"type":' + kind_json + "}"
            return tail, bytes.fromhex(_row_key_with_datatable_prefix(prefix, identity))

        explicit = relationship_declares_interval(rel)
        date_columns = (
            relationship_interval_columns(rel)
            if explicit
            else [validation.time_series_timestamp_column]
        )

        def interval(row, rel=rel, explicit=explicit):
            bounds = (
                relationship_valid_interval(rel, row, idx_label="recovery source")
                if explicit
                else time_series_edge_interval(validation, row)
            )
            if None in bounds:
                raise ValueError("Recovery source has an unbounded relationship interval")
            return _micros(bounds[0]), _micros(bounds[1])

        definitions.append(
            (
                rel,
                _batch_lookup(batch, rel["source_columns"], target),
                _batch_lookup(batch, date_columns, interval),
            )
        )
    for ordinal, row in enumerate(batch.to_pylist()):
        source = source_key(row)
        binary_source = bytes.fromhex(source)
        sources.setdefault(binary_source, ordinal)
        for rel, target, interval in definitions:
            endpoint = target(row)
            if endpoint is None:
                continue
            tail, target_key = endpoint
            low, high = interval(row)
            key = binary_source, rel["relationship_type"], target_key
            existing = observations.get(key)
            if existing is None or rel["relationship_type"] in single_kinds:
                unresolved = hashlib.sha256(
                    ('{"row_key":"' + source + '"' + tail).encode()
                ).digest()
                if rel["relationship_type"] in single_kinds:
                    order = latest_row_order_key(validation, row)
                    candidates.append((*key, low, high, unresolved, *order, first_row + ordinal))
                    continue
                observations[key] = (*key, low, high, unresolved)
            elif low < existing[3] or high > existing[4]:
                observations[key] = (
                    *key,
                    min(low, existing[3]),
                    max(high, existing[4]),
                    existing[5],
                )
    return list(sources.items()), list(observations.values())


def verify_source_graph_remainder(session, *, graph, mapping, table, plan, resolved, check_cancel):
    """Prove source identity coverage and every unmatched pair's missing target.

    Must follow matching all provenance-verified current relationships. An absent
    target is accepted only with the exact retained unresolved-reference key;
    an existing target without its source edge is a failure, never a silent skip.
    """
    from itertools import zip_longest
    from uuid import UUID

    from sqlalchemy import text
    from sqlmodel import col, select

    from backend.core.ontology.branch_visibility import owned_by_clause
    from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
    from backend.models.tables.tabular_ontology import EntityTabularContribution
    from backend.modules.ontology.projection.materialization_dependencies import (
        relationship_dependency_fingerprint,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_checkpoint import (
        read_retained_binding_page,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_relationships import (
        _direct_targets,
    )

    def inputs_current():
        read_retained_binding_page(
            session,
            mapping=mapping,
            table=table,
            plan=plan,
            start_ordinal=plan["prepared_rows"],
            page_size=1,
            check_cancel=check_cancel,
        )
        if (
            relationship_dependency_fingerprint(session, mapping=mapping)
            != plan["relationship_dependencies"]
        ):
            raise ValueError("Source graph relationship dependencies changed")

    inputs_current()
    for item in resolved:
        session.refresh(item.target_mapping, with_for_update={"read": True})
    targets = _direct_targets(mapping, resolved)
    params = dict(checkpoint=plan["checkpoint_run_id"], generation=plan["scratch_generation"])

    def retained_sources():
        cursor = ""
        while True:
            check_cancel()
            rows = (
                session.execute(
                    text("""
                SELECT row_key FROM tabular_materialization_run_entities
                WHERE run_id=CAST(:checkpoint AS uuid) AND generation=CAST(:generation AS uuid)
                  AND row_key>:cursor ORDER BY row_key LIMIT 2000
            """),
                    {**params, "cursor": cursor},
                )
                .scalars()
                .all()
            )
            if not rows:
                return
            yield from rows
            cursor = rows[-1]

    count = 0
    for expected, retained in zip_longest(graph.source_keys(), retained_sources()):
        if expected != retained:
            raise ValueError("Source identities differ from the retained entity checkpoint")
        count += 1
    if count != plan["prepared_rows"]:
        raise ValueError("Source identity count differs from retained preparation")
    unresolved = 0
    for page in graph.remaining():
        check_cancel()
        for kind in {row["kind"] for row in page}:
            target = targets[kind].target_mapping
            keys = {row["target"] for row in page if row["kind"] == kind}
            c = EntityTabularContribution
            found = session.exec(
                select(c.id)
                .where(
                    c.mapping_id == target.id,
                    c.datatable_id == target.datatable_id,
                    c.project_id == mapping.project_id,
                    col(c.tenant_id).is_not_distinct_from(mapping.tenant_id),
                    owned_by_clause(c, mapping.project_branch_id),
                    col(c.row_key).in_(keys),
                    col(c.entity_id).is_not(None),
                    col(c.relationship_id).is_(None),
                )
                .limit(1)
            ).first()
            if found is not None:
                raise ValueError("Source relationship is missing although its target exists")
        key = TabularMaterializationRunKey
        expected = {row["unresolved"] for row in page}
        found = set(
            session.exec(
                select(key.key).where(
                    key.run_id == UUID(params["checkpoint"]),
                    key.generation == UUID(params["generation"]),
                    key.kind == "unresolved_target",
                    col(key.key).in_(expected),
                )
            ).all()
        )
        if found != expected:
            raise ValueError("Missing source targets lack exact retained unresolved evidence")
        unresolved += len(page)
    recorded = session.execute(
        text("""
        SELECT count(*) FROM tabular_materialization_run_keys
        WHERE run_id=CAST(:checkpoint AS uuid) AND generation=CAST(:generation AS uuid)
          AND kind='unresolved_target'
    """),
        params,
    ).scalar_one()
    if recorded != unresolved:
        raise ValueError("Retained unresolved ledger differs from source coverage")
    inputs_current()
    return {"entities": count, "relationships": graph.counts()["matched"], "unresolved": unresolved}
