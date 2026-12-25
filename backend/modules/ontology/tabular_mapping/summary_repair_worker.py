"""Recompute selected numeric summaries without rewriting cached history or edges."""

import math
import uuid
from collections import defaultdict
from datetime import timezone
from itertools import islice

from sqlalchemy import func, text
from sqlmodel import col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_output_repair import TabularOutputRepairBackup as Backup
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition as Definition,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesSourceRef as Source,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesSourceRefCoverage as Coverage,
)
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.entity_profiles.service import materialize_entity_profiles_for_ids
from backend.modules.ontology.property_values.entity_bulk import (
    sync_existing_entity_property_values,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow import _Shadow
from backend.modules.ontology.tabular_mapping.output_repair_plan import REPAIR, require_scope
from backend.modules.ontology.tabular_mapping.summary_repair import (
    summary_params,
    summary_scope_sql,
)
from backend.modules.ontology.timeseries.cache_read import load_cached_series
from backend.modules.ontology.timeseries.source_refs import source_property_view

PAGE_SIZE = 250


def _fields(properties, names):
    return {k: {"present": k in properties, "value": properties.get(k)} for k in names}


def _same_number(left, right):
    if left is None or right is None:
        return left is right
    if isinstance(left, bool) or isinstance(right, bool):
        return False
    try:
        return math.isclose(float(left), float(right), rel_tol=1e-10, abs_tol=1e-10)
    except (ValueError, TypeError):
        return False


def _reduce(series, function):
    shadow = _Shadow(function)
    seen = False
    ambiguous = False
    for bucket in series:
        for stamp, value in zip(bucket.observed_at, bucket.values, strict=True):
            if value is None:
                continue
            seen = True
            key = (1, stamp.replace(tzinfo=timezone.utc).timestamp(), "")
            if function in {"first", "latest"}:
                if key == shadow.key and value != shadow.value:
                    ambiguous = True
                elif shadow.key is None or (
                    key < shadow.key if function == "first" else key > shadow.key
                ):
                    ambiguous = False
            shadow.observe(key, value)
    if ambiguous:
        raise ValueError(
            "Different values share the first or latest timestamp; "
            "these summaries require source ordering from a full materialization."
        )
    return shadow.result() if seen else None


def _definitions(session, mapping, plan):
    coverage = session.exec(
        select(Coverage).where(
            Coverage.mapping_id == mapping.id,
            Coverage.project_id == mapping.project_id,
            col(Coverage.tenant_id).is_not_distinct_from(mapping.tenant_id),
            owned_by_clause(Coverage, mapping.project_branch_id),
        )
    ).one_or_none()
    saved = plan["coverage"]
    if coverage is None or any(str(getattr(coverage, k)) != str(saved[k]) for k in saved):
        raise ValueError("Published time-series coverage changed during summary repair.")
    definitions = session.exec(
        select(Definition).where(
            Definition.mapping_id == mapping.id,
            Definition.project_id == mapping.project_id,
            col(Definition.tenant_id).is_not_distinct_from(mapping.tenant_id),
            owned_by_clause(Definition, mapping.project_branch_id),
            Definition.definition_fingerprint == coverage.definition_fingerprint,
        )
    ).all()
    specs = {p["property"]: p for p in plan["before_config"]["time_series_properties"]}
    if len(definitions) != coverage.definition_count or len(definitions) != len(specs):
        raise ValueError("Published property definitions are incomplete.")
    for d in definitions:
        spec = specs.get(d.property_name)
        if spec is None or any(
            getattr(d, k) != spec[k] for k in ("timestamp_column", "value_column", "value_type")
        ):
            raise ValueError("Property inputs changed; summaries cannot reuse these observations.")
    # Definitions pin observation inputs from their original materialization.
    # Changing only the summary function does not invalidate that history.
    return {d.property_name: d for d in definitions if d.property_name in plan["summaries"]}


def _values(session, mapping, plan, ownership, definitions):
    source_ids = {source for sources in ownership.values() for source in sources}
    sources = session.exec(
        select(Source)
        .join(Entity, Entity.id == Source.entity_id)
        .where(
            col(Source.id).in_(source_ids),
            Source.mapping_id == mapping.id,
            Source.project_id == mapping.project_id,
            col(Source.tenant_id).is_not_distinct_from(mapping.tenant_id),
            owned_by_clause(Source, mapping.project_branch_id),
            Entity.project_id == mapping.project_id,
            col(Entity.tenant_id).is_not_distinct_from(mapping.tenant_id),
            owned_by_clause(Entity, mapping.project_branch_id),
        )
    ).all()
    refs = {
        (s.id, k): source_property_view(s, d, uuid.UUID(plan["parent_id"]))
        for s in sources
        for k, d in definitions.items()
    }
    if len(refs) != len(source_ids) * len(definitions):
        raise ValueError("Summary source references disappeared.")
    if any(s.definition_fingerprint != plan["coverage"]["definition_fingerprint"] for s in sources):
        raise ValueError("Summary source generation changed.")
    cache = load_cached_series(session, refs=list(refs.values()))
    if len(cache) != len(refs):
        raise ValueError(
            "Cached history is missing or stale. Restore this repair, "
            "repair fast reads, then preview summaries again."
        )
    grouped = defaultdict(list)
    for owner, sources in ownership.items():
        for source in sources:
            for name in definitions:
                grouped[(owner, name)].append(cache[refs[(source, name)].id])
    specs = {p["property"]: p for p in plan["before_config"]["time_series_properties"]}
    result = {}
    for entity_id in ownership:
        before, after = {}, {}
        for name, function in plan["summaries"].items():
            series = grouped[(entity_id, name)]
            before[name] = _reduce(series, specs[name].get("shadow", "latest"))
            after[name] = _reduce(series, function)
        result[entity_id] = before, after
    return result


def repair_summaries(session, *, run, mapping, table, phase_checkpoint, progress_callback):
    plan = run.execution_options[REPAIR]
    root = uuid.UUID(plan["root_id"])
    undo = uuid.UUID(plan["undo_root_id"]) if plan.get("undo_root_id") else None
    params = {**summary_params(mapping, plan), "root": root}
    done = session.exec(select(func.count()).select_from(Backup).where(Backup.run_id == root)).one()
    run.rows_processed = done
    session.add(run)
    cursor = session.exec(
        select(Backup.bundle_id)
        .where(Backup.run_id == root)
        .order_by(col(Backup.bundle_id).desc())
        .limit(1)
    ).first()
    ownership = None
    pending = iter(())
    while True:
        phase_checkpoint()
        session.execute(text("SET LOCAL statement_timeout = '30s'"))
        session.execute(text("SET LOCAL lock_timeout = '5s'"))
        session.refresh(mapping, with_for_update=True)
        session.refresh(table, with_for_update=True)
        require_scope(mapping, table)
        # Activation changes the project pointer. Hold it stable for this page,
        # then release it at the next committed cancellation checkpoint.
        session.get(
            Project, mapping.project_id, populate_existing=True, with_for_update={"read": True}
        )
        revision = active_entity_graph_revision_id(session, project_id=mapping.project_id)
        if (
            mapping.mapping_config != plan["before_config"]
            or str(table.live_transaction_id) != plan["source_transaction_id"]
            or (str(revision) if revision else None) != plan["revision_id"]
        ):
            raise ValueError(
                "Mapping, source, or resolution changed; committed repair progress is saved."
            )
        definitions = _definitions(session, mapping, plan)
        if ownership is None:
            # Keep only UUID pairs, once per attempt. Re-scanning the entire
            # source/revision join for every 250 profiles makes repair quadratic.
            ownership = defaultdict(list)
            for entity_id, source_id in session.execute(
                text(summary_scope_sql() + " SELECT entity_id, source_id FROM owners"), params
            ):
                ownership[entity_id].append(source_id)
            if len(ownership) != plan["bundles"]:
                raise ValueError("Summary output coverage changed before repair.")
            restorable = (
                set(session.exec(select(Backup.bundle_id).where(Backup.run_id == undo)).all())
                if undo
                else None
            )
            if restorable is not None:
                run.rows_total = len(restorable)
                session.add(run)
            pending = iter(
                sorted(
                    entity_id
                    for entity_id in ownership
                    if (cursor is None or entity_id > cursor)
                    and (restorable is None or entity_id in restorable)
                )
            )
        ids = list(islice(pending, PAGE_SIZE))
        if not ids:
            break
        entities = session.exec(
            select(Entity)
            .where(
                col(Entity.id).in_(ids),
                Entity.project_id == mapping.project_id,
                col(Entity.tenant_id).is_not_distinct_from(mapping.tenant_id),
                owned_by_clause(Entity, mapping.project_branch_id),
            )
            .order_by(Entity.id)
            .with_for_update()
        ).all()
        if len(entities) != len(ids):
            raise ValueError("An entity moved outside the summary repair scope.")
        previous = (
            {
                b.bundle_id: b.before
                for b in session.exec(
                    select(Backup).where(Backup.run_id == undo, col(Backup.bundle_id).in_(ids))
                ).all()
            }
            if undo
            else {}
        )
        values = (
            {}
            if undo
            else _values(session, mapping, plan, {i: ownership[i] for i in ids}, definitions)
        )
        changed = []
        for entity in entities:
            props = dict(entity.properties or {})
            before = _fields(props, plan["summaries"])
            if undo:
                saved = previous[entity.id]
                if before != saved["after"]:
                    raise ValueError(
                        "A summary changed after repair; restoration cannot overwrite it."
                    )
                after = saved["properties"]
            else:
                old, new = values[entity.id]
                if any(not _same_number(props.get(k), v) for k, v in old.items()):
                    raise ValueError(
                        f"Profile {entity.id} differs from its cached summary; "
                        "refusing to overwrite a correction or incomplete history."
                    )
                after = {k: {"present": v is not None, "value": v} for k, v in new.items()}
            session.add(
                Backup(
                    run_id=root,
                    bundle_id=entity.id,
                    before={"kind": "summaries", "properties": before, "after": after},
                )
            )
            if before != after:
                for k, state in after.items():
                    if state["present"]:
                        props[k] = state["value"]
                    else:
                        props.pop(k, None)
                entity.properties = props
                entity.updated_at = utcnow()
                session.add(entity)
                changed.append(entity.id)
        if changed:
            session.flush()
            sync_existing_entity_property_values(
                session,
                tenant_id=mapping.tenant_id,
                project_id=mapping.project_id,
                entity_ids=changed,
                property_names=plan["summaries"],
            )
            materialize_entity_profiles_for_ids(
                session,
                changed,
                actor_id=run.actor_id,
                generate_llm_summaries=False,
                # These pages are already bounded. Python profile consolidation
                # avoids expensive SQL JSON digests for every untouched field.
                large_run=False,
            )
        done += len(ids)
        cursor = ids[-1]
        run.rows_processed = done
        session.add(run)
        if progress_callback:
            progress_callback("updating_profile_summaries", done, run.rows_total)
    expected = (
        session.exec(select(func.count()).select_from(Backup).where(Backup.run_id == undo)).one()
        if undo
        else plan["bundles"]
    )
    if done != expected:
        raise ValueError("Summary output coverage changed; refusing to certify completion.")
