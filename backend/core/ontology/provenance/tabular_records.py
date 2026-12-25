"""Virtual property evidence from durable row and time-series source contracts."""

from __future__ import annotations

from typing import Any

from backend.modules.asset_locators import format_locator_breadcrumb, validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.ontology.tabular_mapping.common import _NAME_TEMPLATE_TOKEN_RE
from backend.modules.ontology.tabular_mapping.materialization.row_values import (
    mapped_property_value,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series import (
    _definition_fingerprint,
    _property_signature,
)
from backend.modules.ontology.tabular_mapping.validation.fields import _render_canonical_name


def virtual_record(candidate: dict[str, Any], property_name: str) -> dict[str, Any]:
    # Import here: the public property facade itself imports the read module.
    from backend.core.ontology.provenance.properties import value_fingerprint, value_type

    source, producer = (candidate[key] for key in ("source", "producer"))
    config = normalized_config(candidate["config"])
    series = candidate["kind"] == "series"
    transaction = producer["source_transaction_id"] if series else source["source_transaction_id"]
    identity = source["identity_filter"] if series else source["identity_values"]
    if series:
        definition = certified_definition(candidate)
        columns = list(dict.fromkeys([definition["value_column"], definition["timestamp_column"]]))
        fingerprint = None
        kind = definition["value_type"]
        locator = {"identity": identity, "columns": columns, "transaction_id": transaction}
    else:
        columns, value = scalar_source(config, source, property_name)
        fingerprint, kind = value_fingerprint(value), value_type(value)
        locator = {
            "row_key": source["row_key"],
            "identity": identity,
            "columns": columns,
            "transaction_id": transaction,
        }
    record = {
        "id": source["id"],
        "target_kind": "entity_property",
        "property_name": property_name,
        "value_fingerprint": fingerprint,
        "value_type": kind,
        "status": "active",
        "source": {
            "kind": "datatable",
            "id": source["datatable_id"],
            "locator": validate_asset_locator(AssetKind.DATATABLE, locator),
            "breadcrumb": format_locator_breadcrumb(AssetKind.DATATABLE, locator),
        },
        "output": {
            "kind": "entity",
            "entity_id": source["entity_id"],
            "relationship_id": None,
            "locator": {"property": property_name},
            "breadcrumb": property_name,
        },
        "mapping_id": source["mapping_id"],
        "mapping_version": candidate["mapping_version"],
        "materialization_run_id": producer["id"],
        "source_transaction_id": transaction,
        "source_columns": columns,
        "identity_values": identity,
        "emitter": {"kind": "tabular_materialization", "actor_id": producer.get("actor_id")},
        "confidence": source.get("confidence"),
        "projection_run_id": source.get("projection_run_id"),
        "projector_id": source.get("projector_id"),
        "write_scope": source.get("write_scope"),
        "review_status": source.get("review_status", "accepted"),
        "created_at": source["created_at"],
        "evidence_kind": "source_set" if series else "source_row",
        "accepted_run_id": str(candidate["accepted_run_id"]),
        "citation": None,
    }
    if not series:
        record["source"]["column_types"] = {
            column["name"]: column.get("type")
            for column in candidate.get("source_schema") or []
            if column.get("name") in columns
        }
    if series:
        shadow = definition["shadow"]
        record["derivation"] = {
            "kind": "current_shadow",
            "reduction": shadow,
            "timestamp_column": definition["timestamp_column"],
            "value_column": definition["value_column"],
            "null_semantics": (
                "empty values or timestamps excluded; numeric reductions exclude "
                "non-finite/non-numeric values"
            ),
            "tie_semantics": "later source row"
            if shadow == "latest"
            else "earlier source row"
            if shadow == "first"
            else "all eligible observations",
            "point_count": None,
            "point_count_status": "lazy",
            "definition_fingerprint": definition["definition_fingerprint"],
        }
        record["timeline"] = {
            "entity_id": source["entity_id"],
            "property_name": property_name,
            "source_ref_id": source["id"],
            "transaction_id": transaction,
            "materialization_run_id": producer["id"],
        }
    return record


def certified_definition(candidate: dict[str, Any]) -> dict[str, Any]:
    source, coverage, definition, producer = (
        candidate.get(key) for key in ("source", "coverage", "definition", "producer")
    )
    config = normalized_config(candidate["config"])
    current_config = config
    repair = candidate.get("repair_plan")
    if repair is not None:
        if (
            not isinstance(repair, dict)
            or repair.get("after_config") != candidate["config"]
            or not producer
            or repair.get("source_transaction_id") != producer.get("source_transaction_id")
            or not isinstance(candidate.get("published_properties"), list)
        ):
            raise ValueError("Repaired property evidence has no valid observation publication")
        config = normalized_config({"time_series_properties": candidate["published_properties"]})
        if [p[:4] for p in _property_signature(config["time_series_properties"])] != [
            p[:4] for p in _property_signature(current_config.get("time_series_properties") or [])
        ]:
            raise ValueError("Repair changed observation inputs; cannot reuse original evidence")
    expected = _definition_fingerprint(config.get("time_series_properties") or [])
    spec = next(
        (
            item
            for item in config.get("time_series_properties", [])
            if definition and item["property"] == definition.get("property_name")
        ),
        None,
    )
    if (
        not source
        or not coverage
        or not definition
        or not producer
        or not producer.get("source_transaction_id")
        or coverage.get("materialization_run_id") != producer["id"]
        or any(
            item.get("definition_fingerprint") != expected
            for item in (source, coverage, definition)
        )
        or coverage.get("definition_count") != len(config.get("time_series_properties") or [])
        or spec is None
        or any(
            definition.get(key) != spec.get(key)
            for key in ("value_column", "timestamp_column", "value_type")
        )
        or definition.get("shadow") != spec.get("shadow", "latest")
    ):
        raise ValueError("Time-series property evidence is not certified for the accepted mapping")
    current_spec = next(
        p
        for p in current_config["time_series_properties"]
        if p["property"] == definition["property_name"]
    )
    return {**definition, "shadow": current_spec["shadow"]}


def normalized_config(config: dict[str, Any]) -> dict[str, Any]:
    """Match admitted spec normalization without validating against a later table schema."""
    return {
        **config,
        "name_template": str(config.get("name_template") or "").strip() or None,
        "property_mappings": [
            {
                **item,
                "property": str(item.get("property") or "").strip(),
                "column": str(item.get("column") or "").strip(),
                "type": str(item.get("type") or "string").strip(),
            }
            for item in config.get("property_mappings") or []
        ],
        "time_series_properties": [
            {
                **{
                    key: str(item.get(key) or "").strip()
                    for key in ("property", "timestamp_column", "value_column", "value_type")
                },
                "shadow": str(item.get("shadow") or "latest").strip(),
            }
            for item in config.get("time_series_properties") or []
        ],
    }


def scalar_source(
    config: dict[str, Any], source: dict[str, Any], name: str
) -> tuple[list[str], Any]:
    row = source["source_columns"]
    if name != "canonical_name":
        spec = next(item for item in config["property_mappings"] if item["property"] == name)
        return [spec["column"]], mapped_property_value(row.get(spec["column"]), spec)
    template = config.get("name_template")
    tokens = _NAME_TEMPLATE_TOKEN_RE.findall(template or "")
    rendered = _NAME_TEMPLATE_TOKEN_RE.sub(
        lambda match: "" if row.get(match.group(1)) is None else str(row[match.group(1)]),
        template or "",
    ).strip()
    columns = (
        tokens
        if rendered
        else [config["name_column"]]
        if (config.get("name_column") and row.get(config["name_column"]) not in (None, ""))
        else list(config["identity_columns"])
    )
    return columns, _render_canonical_name(
        row=row,
        identities=source["identity_values"],
        name_template=template,
        name_column=config.get("name_column"),
    )
