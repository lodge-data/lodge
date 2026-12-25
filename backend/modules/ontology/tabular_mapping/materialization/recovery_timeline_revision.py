"""Compact PostgreSQL row-version fences for phased timeline verification."""

import hashlib
import json
from uuid import UUID

from sqlalchemy import text

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_filter_key
from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    definition_fingerprint,
)


def _specifications(mapping, *, shared_owner):
    tenant = "r.tenant_id IS NULL" if mapping.tenant_id is None else "r.tenant_id=:tenant"

    def scope(table):
        return f"r.project_id=:project AND {tenant} AND " + same_scope_sql(
            "r.project_branch_id", ":branch", left_table=table
        )

    ref_scope = scope("entity_timeseries_property_refs")
    ref_predicate = (
        f"{ref_scope} AND r.mapping_id=:mapping AND r.entity_id=:entity "
        "AND r.identity_filter_key=:identity"
    )
    specifications = [
        (
            "source",
            "entity_timeseries_source_refs",
            "r.id::text",
            f"{scope('entity_timeseries_source_refs')} AND r.id=:source AND r.mapping_id=:mapping",
            1,
            1,
        ),
        ("entity", "entities", "r.id::text", f"{scope('entities')} AND r.id=:entity", 1, 1),
        (
            "contribution",
            "entity_tabular_contributions",
            "r.id::text",
            f"{scope('entity_tabular_contributions')} "
            "AND r.id=:contribution AND r.mapping_id=:mapping",
            1,
            1,
        ),
        (
            "definition",
            "entity_timeseries_property_definitions",
            "r.id::text",
            f"{scope('entity_timeseries_property_definitions')} "
            "AND r.mapping_id=:mapping AND r.definition_fingerprint=:definition",
            1,
            1024,
        ),
        ("reference", "entity_timeseries_property_refs", "r.id::text", ref_predicate, 0, 1024),
        ("normalized", "entity_timeseries_cache", "r.id::text", "r.source_ref_id=:source", 0, 1024),
        (
            "matrix",
            "entity_timeseries_source_cache",
            "r.timestamp_column",
            "r.source_ref_id=:source",
            1,
            1,
        ),
        (
            "claim",
            "entity_identifier_claims",
            "r.id::text",
            "r.entity_tabular_contribution_id=:contribution AND r.revoked_at IS NULL",
            0,
            10000,
        ),
    ]
    if shared_owner:
        specifications.extend(
            [
                (
                    "owner_mapping",
                    "tabular_ontology_mappings",
                    "r.id::text",
                    f"{scope('tabular_ontology_mappings')} AND r.id=:owner_mapping",
                    1,
                    1,
                ),
                (
                    "owner_contribution",
                    "entity_tabular_contributions",
                    "r.id::text",
                    f"{scope('entity_tabular_contributions')} AND r.id=:owner_contribution "
                    "AND r.mapping_id=:owner_mapping AND r.entity_id=:entity",
                    1,
                    1,
                ),
            ]
        )
    return specifications


def _group_rows(rows, count):
    groups = [[] for _ in range(count)]
    for index, key, revision in rows:
        if key is not None:
            groups[index].append((key, revision))
    return groups


def _cache_revision_groups(session, *, column, owners, count, counts_only=False):
    """Read a bounded key set without one cache index probe per joined reference."""
    if column not in {"source_ref_id", "ref_id"}:
        raise ValueError("Invalid timeline cache revision key")
    groups = [[] for _ in range(count)]
    if not owners:
        return groups
    predicate = f"r.{column}=ANY(CAST(:keys AS uuid[]))"
    keys = list(owners)
    if counts_only:
        rows = session.execute(
            text(
                f"SELECT r.{column}::text,count(*) FROM entity_timeseries_cache r "
                f"WHERE {predicate} GROUP BY r.{column}"
            ),
            {"keys": keys},
        ).all()
        for anchor, size in rows:
            if not 0 <= size <= 1024:
                raise ValueError("Timeline cache revision coverage exceeded its bound")
            for index in owners[anchor]:
                groups[index].extend([None] * size)
        return groups
    rows = session.execute(
        text(
            f"SELECT r.id::text,r.xmin::text,r.{column}::text FROM entity_timeseries_cache r "
            f"WHERE {predicate} ORDER BY 1 LIMIT :limit FOR SHARE OF r"
        ),
        {"keys": keys, "limit": count * 1024 + 1},
    )
    for key, revision, anchor in rows:
        if anchor not in owners:
            raise ValueError("Timeline cache location no longer belongs to its reference")
        for index in owners[anchor]:
            groups[index].append((key, revision))
    return groups


def timeline_output_revision(session, *, mapping, binding, check_cancel, cache_fence=None):
    """Capture an attempt-local digest while the value verifier's locks are held."""
    return timeline_output_revisions(
        session,
        mapping=mapping,
        bindings=[binding],
        check_cancel=check_cancel,
        cache_fence=cache_fence,
    )[0]


def timeline_output_revisions(
    session,
    *,
    mapping,
    bindings,
    check_cancel,
    cache_fence=None,
):
    """Fence at most 32 outputs with bounded, shared-locked lateral reads.

    Each binding retains ordered non-cache (kind, key, xmin) digests and set
    boundaries. Independent cache generations retain the complete value proof across commits.
    Limits apply independently to every binding, including empty
    sets. Mapping-wide definitions are read once per page, under the same locks.
    Database-maintained entity generations guard all cache mutations.
    These xmin digests are attempt-local; freezing or transaction-ID wraparound
    cannot justify reuse across attempts. Caller owns the final transaction,
    input pins, deadline and coverage checks.
    """
    if not 1 <= len(bindings) <= 32:
        raise ValueError("Timeline revision page must contain 1 through 32 bindings")
    if cache_fence is not None:
        for binding in bindings:
            cache_fence.require_source(session, mapping=mapping, binding=binding)
    params = dict(
        mapping=mapping.id,
        project=mapping.project_id,
        tenant=mapping.tenant_id,
        branch=mapping.project_branch_id,
        definition=definition_fingerprint(mapping.mapping_config.get("time_series_properties", [])),
    )
    names = ("source", "entity", "contribution", "identity", "owner_mapping", "owner_contribution")
    values = []
    for index, binding in enumerate(bindings):
        owner = binding.get("shared_owner") or {}
        entries = (
            binding["source_id"],
            binding["entity_id"],
            binding["contribution_id"],
            _identity_filter_key(binding["identity_filter"]),
            owner.get("mapping_id"),
            owner.get("contribution_id"),
        )
        casts = []
        for name, value in zip(names, entries, strict=True):
            param = f"{name}_{index}"
            params[param] = value
            casts.append(f"CAST(:{param} AS {'text' if name == 'identity' else 'uuid'})")
        values.append(f"({index}," + ",".join(casts) + ")")
    bindings_sql = "(VALUES " + ",".join(values) + ") AS b(ordinal," + ",".join(names) + ")"
    digests = [hashlib.sha256() for _ in bindings]

    def add(index, kind, rows, minimum, maximum):
        if not minimum <= len(rows) <= maximum:
            raise ValueError(f"Timeline {kind} revision coverage changed or exceeded its bound")
        digest = digests[index]
        if cache_fence is None or kind not in {"normalized", "legacy"}:
            for key, revision in rows:
                digest.update(json.dumps([kind, key, revision], separators=(",", ":")).encode())
        digest.update(json.dumps([kind, len(rows)]).encode())

    specifications = _specifications(
        mapping, shared_owner=any(binding.get("shared_owner") for binding in bindings)
    )
    queries = [
        (
            kind,
            f"SELECT {key} AS key,r.xmin::text AS revision FROM {table} r WHERE {predicate}",
            minimum,
            maximum,
            "r",
        )
        for kind, table, key, predicate, minimum, maximum in specifications
    ]
    source_owners = {}
    for index, binding in enumerate(bindings):
        source_owners.setdefault(str(UUID(str(binding["source_id"]))), []).append(index)
    reference = None
    for kind, query, minimum, maximum, lock_alias in queries:
        check_cancel()
        if kind == "normalized":
            if cache_fence is not None and cache_fence.sealed:
                counts = dict(
                    session.execute(
                        text(
                            "SELECT source_ref_id::text,count(*) FROM entity_timeseries_cache "
                            "WHERE source_ref_id=ANY(CAST(:keys AS uuid[])) GROUP BY source_ref_id"
                        ),
                        {"keys": list(source_owners)},
                    ).all()
                )
                for index, binding in enumerate(bindings):
                    count = counts.get(str(UUID(str(binding["source_id"]))), 0)
                    if count != cache_fence.counts(binding["source_id"])[kind]:
                        raise ValueError("Timeline normalized cache coverage changed")
                    add(index, kind, [None] * count, minimum, maximum)
            else:
                groups = _cache_revision_groups(
                    session,
                    column="source_ref_id",
                    owners=source_owners,
                    count=len(bindings),
                    counts_only=cache_fence is not None,
                )
                for index, group in enumerate(groups):
                    add(index, kind, group, minimum, maximum)
                    if cache_fence is not None:
                        cache_fence.record_count(kind, bindings[index]["source_id"], len(group))
            continue
        params["limit"] = maximum + 1
        query += f" ORDER BY 1 LIMIT :limit FOR SHARE OF {lock_alias}"
        if kind == "definition":
            rows = session.execute(text(query), params).all()
            if not minimum <= len(rows) <= maximum:
                raise ValueError(
                    "Timeline definition revision coverage changed or exceeded its bound"
                )
            encoded = (
                b"".join(
                    json.dumps([kind, key, revision], separators=(",", ":")).encode()
                    for key, revision in rows
                )
                + json.dumps([kind, len(rows)]).encode()
            )
            for digest in digests:
                digest.update(encoded)
            continue
        # Replace only named per-binding parameters; mapping/tenant scope stays
        # parameterized. The outer join represents an empty set explicitly.
        for name in sorted(names, key=len, reverse=True):
            query = query.replace(f":{name}", f"b.{name}")
        owner_kind = kind.startswith("owner_")
        where = " WHERE b.owner_mapping IS NOT NULL" if owner_kind else ""
        statement = text(
            f"SELECT b.ordinal,q.key,q.revision FROM {bindings_sql} "
            f"LEFT JOIN LATERAL ({query}) q ON TRUE{where} ORDER BY b.ordinal,q.key"
        )
        groups = _group_rows(session.execute(statement, params), len(bindings))
        if kind == "reference":
            reference = (statement, params.copy(), groups)
        for index, group in enumerate(groups):
            if not owner_kind or bindings[index].get("shared_owner"):
                add(index, kind, group, minimum, maximum)
    if reference is None:
        raise ValueError("Timeline revision fence requires scoped references")
    statement, reference_params, reference_groups = reference
    reference_owners = {}
    for index, group in enumerate(reference_groups):
        for key, _ in group:
            reference_owners.setdefault(key, []).append(index)
    check_cancel()
    if cache_fence is not None and cache_fence.sealed:
        for index, refs in enumerate(reference_groups):
            count = cache_fence.counts(bindings[index]["source_id"])["legacy"]
            if count != len(refs):
                raise ValueError("Timeline legacy reference coverage changed")
            add(index, "legacy", [None] * count, 0, 1024)
        if (
            _group_rows(session.execute(statement, reference_params), len(bindings))
            != reference_groups
        ):
            raise ValueError("Timeline reference coverage changed during cache revision checks")
        check_cancel()
        return [digest.hexdigest() for digest in digests]
    legacy = _cache_revision_groups(
        session,
        column="ref_id",
        owners=reference_owners,
        count=len(bindings),
        counts_only=cache_fence is not None,
    )
    if cache_fence is not None:
        # Every scoped reference must have exactly one cache row. The database
        # unique(ref_id) constraint makes this complete coverage. Inserts and
        # replacements also advance the guarded generation. Current references
        # are still reread and included in the original ordered revision digest.
        if any(
            len(group) != len(refs) for group, refs in zip(legacy, reference_groups, strict=True)
        ):
            raise ValueError("Timeline legacy cache coverage is incomplete")
    check_cancel()
    # Cached reference IDs must not hide a reference inserted while checking
    # legacy rows. Existing references and cache generations retain shared locks.
    if _group_rows(session.execute(statement, reference_params), len(bindings)) != reference_groups:
        raise ValueError("Timeline reference coverage changed during cache revision checks")
    for index, group in enumerate(legacy):
        add(index, "legacy", group, 0, 1024)
        if cache_fence is not None:
            cache_fence.record_count("legacy", bindings[index]["source_id"], len(group))
    check_cancel()
    return [digest.hexdigest() for digest in digests]
