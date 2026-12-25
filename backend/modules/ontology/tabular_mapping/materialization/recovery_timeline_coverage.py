"""Bounded reverse coverage for verified current timeline outputs."""

import json
from itertools import zip_longest

from sqlalchemy import text
from sqlmodel import select

from backend.core.ontology.branch_visibility import owned_by_clause, owner_of
from backend.models.tables.tabular_ontology import EntityTabularContribution as Contribution
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef as Source
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_coverage import (
    _claim_stream,
    _scope,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import require_scope
from backend.modules.ontology.timeseries.cache_source import identity_key


def verify_timeline_coverage(session, *, mapping, table, pins, bindings, spool, check_cancel):
    """Require exact current output sets after value checks, without publishing completion.

    Caller retains the recovery lease and separately fences all observed revisions
    before final publication. A restart repeats coverage because new UUIDs can
    precede a saved cursor. No source data, outputs or history are mutated.
    """
    try:
        if not 0 < len(bindings) <= 4000:
            raise ValueError("Timeline coverage requires bounded nonempty bindings")

        def check():
            check_cancel()
            session.refresh(mapping)
            session.refresh(table)
            require_scope(mapping, table)
            if (
                pins.get("mapping_fingerprint") != mapping_content_fingerprint(mapping)
                or pins.get("schema_fingerprint") != mapping.schema_fingerprint
                or pins.get("source_transaction_id") != str(table.live_transaction_id)
                or table.live_transaction_id is None
                or mapping.mapping_config.get("relationship_mappings")
            ):
                raise ValueError("Timeline coverage inputs changed")

        check()
        cached = spool.require_coverage()
        identity_columns = sorted(mapping.mapping_config["identity_columns"])
        identities = [
            json.dumps(
                identity_key(row["identity_values"], identity_columns),
                ensure_ascii=False,
                separators=(",", ":"),
            )
            for row in bindings
        ]
        expected_sources = {(row["source_id"], row["entity_id"]) for row in bindings}
        expected_contributions = {
            (row["contribution_id"], row["entity_id"], row["row_key"]) for row in bindings
        }
        claim_ids = []
        for row in bindings:
            if len(claim_ids) + len(row["claim_revisions"]) > 10000:
                raise ValueError("Timeline claim coverage exceeds its bound")
            claim_ids.extend(str(item[0]) for item in row["claim_revisions"])
        if (
            cached["identities"] != len(bindings)
            or len(set(identities)) != len(bindings)
            or len(expected_sources) != len(bindings)
            or len({row["entity_id"] for row in bindings}) != len(bindings)
            or len({row["contribution_id"] for row in bindings}) != len(bindings)
            or len(set(claim_ids)) != len(claim_ids)
            or set(identities)
            != {row[0] for row in spool.db.execute("SELECT identity FROM identities")}
        ):
            raise ValueError("Timeline bindings do not uniquely cover the complete source")
        owner = owner_of(mapping, session=session)
        actual_sources = session.exec(
            select(Source.id, Source.entity_id)
            .where(
                Source.mapping_id == mapping.id,
                Source.tenant_id == mapping.tenant_id,
                Source.project_id == mapping.project_id,
                owned_by_clause(Source, owner),
            )
            .limit(4001)
        ).all()
        check()
        # Include malformed and legacy relationship rows so predicates cannot
        # hide extra outputs from an entity-only recovery.
        actual_contributions = session.exec(
            select(Contribution.id, Contribution.entity_id, Contribution.row_key)
            .where(
                Contribution.mapping_id == mapping.id,
                Contribution.tenant_id == mapping.tenant_id,
                Contribution.project_id == mapping.project_id,
                owned_by_clause(Contribution, owner),
            )
            .limit(4001)
        ).all()
        if (
            set(actual_sources) != expected_sources
            or set(actual_contributions) != expected_contributions
        ):
            raise ValueError("Current timeline sources or contributions exceed verified coverage")
        params = dict(
            project=mapping.project_id,
            tenant=mapping.tenant_id,
            branch=mapping.project_branch_id,
            mapping=mapping.id,
            mapping_text=str(mapping.id),
            table=table.id,
            projector=f"tabular_relationship_join:{mapping.id}",
            limit=1000,
        )
        bundle_scope = _scope("tabular_relationship_bundles", mapping.tenant_id)
        check()
        if (
            session.execute(
                text(
                    f"SELECT 1 FROM tabular_relationship_bundles c "
                    f"WHERE {bundle_scope} AND c.mapping_id=:mapping LIMIT 1"
                ),
                params,
            ).first()
            is not None
        ):
            raise ValueError("Entity-only timeline recovery has unverified relationship bundles")
        scope = _scope("ontology_relationship_contributions", mapping.tenant_id)
        check()
        if (
            session.execute(
                text(f"""
            SELECT c.id FROM ontology_relationship_contributions c
            WHERE {scope} AND c.projector_id=:projector AND c.write_scope=:projector
              AND c.source_asset_kind='datatable' AND c.source_asset_id=:table
              AND c.status='active' LIMIT 1
        """),
                params,
            ).first()
            is not None
        ):
            raise ValueError("Entity-only timeline recovery has unverified relationships")
        sentinel = object()
        for current, expected in zip_longest(
            _claim_stream(session, mapping, params, check),
            ((value,) for value in sorted(claim_ids)),
            fillvalue=sentinel,
        ):
            if current != expected:
                raise ValueError("Current timeline claims exceed verified coverage")
        check()
        return dict(
            entities=len(bindings),
            sources=len(bindings),
            claims=len(claim_ids),
            relationships=0,
            observations=cached["observations"],
        )
    except BaseException:
        spool.failed = True
        raise
