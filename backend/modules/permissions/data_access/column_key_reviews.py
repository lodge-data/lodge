"""Owner maintenance for source-proven column keys before access-policy cutover."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any, cast

from sqlalchemy import text
from sqlmodel import Session

# Names and keys are fixed server-owned metadata, never caller SQL.
_ROWS = {
    "instances": (
        "classification_instance_effects",
        ("project_id", "rule_id", "target_kind", "instance_id", "operation", "property_name"),
    ),
    "properties": (
        "property_rule_contributions",
        ("project_id", "target_kind", "target_id", "property_name", "rule_id"),
    ),
    "operations": (
        "operation_rule_contributions",
        (
            "project_id",
            "target_kind",
            "target_id",
            "operation",
            "property_name",
            "source_kind",
            "source_id",
        ),
    ),
}


def _evidence(session: Session, project: uuid.UUID, target: uuid.UUID) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        session.execute(
            text("SELECT lodge_private.table_column_key_evidence(:p,:id)"),
            {"p": project, "id": target},
        ).scalar_one(),
    )


def _names(evidence: Mapping[str, Any], instance: str | None = None) -> set[str]:
    names = {
        c["name"]
        for t in evidence["tables"]
        if instance is None or t["id"] == instance
        for c in t.get("columns", [])
        if isinstance(c, dict) and isinstance(c.get("name"), str)
    }
    for saved in evidence["schemas"]:
        if instance is not None and saved["datatable_id"] != instance:
            continue
        names.update(
            c["name"]
            for c in saved.get("schema_snapshot", [])
            if isinstance(c, dict) and isinstance(c.get("name"), str)
        )
    return names


def _canonical(session: Session, names: set[str]) -> dict[str, str]:
    return {
        name: key
        for name, key in session.execute(
            text("SELECT name,pg_catalog.lower(name) FROM unnest(CAST(:names AS text[])) name"),
            {"names": sorted(names)},
        ).all()
    }


def _plan(
    evidence: Mapping[str, Any], canonical: Mapping[str, str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rules = {str(r["id"]): r for r in evidence["rules"]}
    changes: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for bucket in (*_ROWS, "fields"):
        for row in evidence[bucket]:
            schema = _names(evidence, row["instance_id"] if bucket == "instances" else None)
            key = row["property_name"]
            if not key:
                continue
            source_kind = "rule" if bucket in {"instances", "properties"} else row["source_kind"]
            source_id = str(row.get("rule_id", row.get("source_id")))
            originals = row.get("original_property_names")
            rule = rules.get(source_id) if source_kind == "rule" else None
            if source_kind == "rule" and (
                rule is None
                or not rule["enabled"]
                or rule["kind"] != "classification"
                or rule["version"] != rule["applied_version"]
            ):
                issues.append(
                    {
                        "bucket": bucket,
                        "row": row,
                        "reason": "Applied rule source is unavailable or changed",
                    }
                )
                continue
            if originals is None and rule is not None:
                candidates = [
                    name
                    for name in rule["definition"].get("properties", [])
                    if name in schema and key in {name.lower(), name.casefold(), canonical[name]}
                ]
                if len(candidates) == 1:
                    originals = candidates
            if originals is not None:
                allowed = set(rule["definition"].get("properties", [])) if rule else schema
                normalized = {
                    canonical[name] for name in originals if name in schema and name in allowed
                }
                if (
                    not originals
                    or len(normalized) != 1
                    or any(
                        name not in schema
                        or name not in allowed
                        or key not in {name.lower(), name.casefold(), canonical[name]}
                        for name in originals
                    )
                ):
                    issues.append(
                        {
                            "bucket": bucket,
                            "row": row,
                            "reason": "Ambiguous original source column",
                            "candidates": originals,
                        }
                    )
                    continue
                name = next(iter(normalized))
                if name != key or row.get("original_property_names") is None:
                    changes.append(
                        {"bucket": bucket, "row": row, "name": name, "originals": originals}
                    )
            elif source_kind == "rule":
                issues.append(
                    {
                        "bucket": bucket,
                        "row": row,
                        "reason": "Unproven original applied rule column",
                    }
                )
            else:
                aliases = [
                    name
                    for name in schema
                    if key in {name.lower(), name.casefold()} and canonical[name] != key
                ]
                if aliases or key not in canonical.values():
                    issues.append(
                        {
                            "bucket": bucket,
                            "row": row,
                            "reason": "Source requires its own column provenance or rerun",
                            "candidates": aliases,
                        }
                    )
    return changes, issues


def _rename(session: Session, change: Mapping[str, Any]) -> None:
    table, keys = _ROWS[change["bucket"]]
    row = change["row"]
    params = {name: row[name] for name in keys}
    params["normalized"] = change["name"]
    params["originals"] = change["originals"]
    where = " AND ".join(f"{name}=:{name}" for name in keys)
    if change["name"] == row["property_name"]:
        session.execute(
            text(
                f"UPDATE lodge_private.{table} SET original_property_names="
                f"CAST(:originals AS text[]) WHERE {where}"
            ),
            params,
        )
        return
    # Reinsert the actual existing row: source, instance and tuple stay attached.
    # If two equivalent keys coexist, retain both requirements by intersection.
    session.execute(
        text(
            f"INSERT INTO lodge_private.{table} SELECT (jsonb_populate_record("
            f"NULL::lodge_private.{table},"
            f"to_jsonb(c)||jsonb_build_object('property_name',CAST(:normalized AS text),"
            "'original_property_names',to_jsonb(CAST(:originals AS text[]))))).* "
            f"FROM lodge_private.{table} c WHERE {where} "
            f"ON CONFLICT({','.join(keys)}) DO UPDATE SET tuple_id="
            "public.lodge_combine_access_tuples(EXCLUDED.project_id,"
            f"ARRAY[{table}.tuple_id,EXCLUDED.tuple_id]),original_property_names="
            "lodge_private.merge_column_originals(jsonb_build_array("
            f"to_jsonb({table}.original_property_names),to_jsonb(EXCLUDED.original_property_names)))"
        ),
        params,
    )
    session.execute(text(f"DELETE FROM lodge_private.{table} WHERE {where}"), params)


def review_table_column_keys(
    session: Session, project_id: uuid.UUID, table_id: uuid.UUID
) -> dict[str, Any]:
    """Repair a complete source-proven target or quarantine it without changing its rows.

    This never grants access or impersonates a person. The owner caller must commit
    the review and its holds; errors propagate so partial repairs roll back.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
        {"p": project_id},
    )
    target = session.execute(
        text("SELECT lodge_private.logical_access_target(:p,'datatable',:id)"),
        {"p": project_id, "id": table_id},
    ).scalar_one()
    session.execute(
        text(
            "SELECT d.id FROM data_tables d WHERE d.project_id=:p AND (d.id=:id OR EXISTS("
            "SELECT 1 FROM lodge_private.asset_access_instances i WHERE i.project_id=:p "
            "AND i.asset_kind='datatable' AND i.asset_id=d.id "
            "AND i.logical_asset_id=:id)) ORDER BY d.id FOR UPDATE NOWAIT"
        ),
        {"p": project_id, "id": target},
    ).all()
    session.execute(
        text(
            "SELECT id FROM access_rules WHERE project_id=:p ORDER BY id FOR NO KEY UPDATE NOWAIT"
        ),
        {"p": project_id},
    ).all()
    before = _evidence(session, project_id, target)
    names = _names(before)
    names.update(
        name for rule in before["rules"] for name in rule["definition"].get("properties", [])
    )
    changes, issues = _plan(before, _canonical(session, names))
    if not before["tables"] and any(before[key] for key in (*_ROWS, "fields")):
        issues.append({"reason": "Physical source schema is unavailable"})
    if not issues:
        for change in changes:
            _rename(session, change)
        if changes:
            session.execute(
                text("SELECT lodge_private.refresh_property_projection(:p,'datatable',:id)"),
                {"p": project_id, "id": target},
            )
    after = _evidence(session, project_id, target)
    status = "quarantined" if issues else "repaired" if changes else "verified"
    review_id = session.execute(
        text(
            "SELECT lodge_private.record_table_column_key_review(:p,:id,CAST(:before AS jsonb),"
            "CAST(:after AS jsonb),CAST(:issues AS jsonb),:status)"
        ),
        {
            "p": project_id,
            "id": target,
            "before": json.dumps(before),
            "after": json.dumps(after),
            "issues": json.dumps(issues),
            "status": status,
        },
    ).scalar_one()
    return {
        "id": review_id,
        "status": status,
        "changed": 0 if issues else len(changes),
        "issues": issues,
    }


def assert_table_column_keys_ready(session: Session) -> None:
    """Read-only final cutover fence; unreviewed or changed evidence refuses retirement."""
    session.execute(text("SELECT lodge_private.assert_table_column_keys_ready()"))
