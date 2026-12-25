"""SQL fragments for source-defined composite-key resolution."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.identity_resolution.composite_keys.related_entity_sql import (
    related_entity_join_sql,
    related_entity_params,
)
from backend.modules.ontology.identity_resolution.types import RELATED_ENTITY_COMPONENT_KIND


def entity_payload_hash_expression() -> str:
    return "md5((coalesce(properties::jsonb, '{}'::jsonb) - '_tabular'::text)::text)"


def same_source_divergence_expression() -> str:
    """Whether a key block holds two rows of one source with different payloads.

    There are more (source, payload) combinations than sources exactly when
    some source contributes more than one payload.
    """

    return (
        f"count(DISTINCT (source_asset_id, {entity_payload_hash_expression()})) "
        "FILTER (WHERE source_asset_id IS NOT NULL) > count(DISTINCT source_asset_id)"
    )


def component_expression(
    session: Session,
    component: dict[str, Any],
    *,
    index: int,
    joins: list[str],
    params: dict[str, Any],
) -> str:
    kind = str(component["kind"])
    if kind == "identifier":
        alias = f"claim_{index}"
        params[f"namespace_{index}"] = component["namespace"]
        joins.append(
            f"""
            JOIN entity_identifier_claims {alias}
              ON {alias}.entity_id = e.id
             AND {alias}.project_id = :project_id
             AND {tenant_predicate_sql(alias)}
             AND {alias}.revoked_at IS NULL
             AND {alias}.namespace_name = :namespace_{index}
            """
        )
        return f"NULLIF({alias}.normalized_value, '')"
    if kind in {"property", "source_locator"}:
        column = "e.properties" if kind == "property" else "e.source_locator"
        args: list[str] = []
        for path_index, segment in enumerate(component["path"]):
            param_name = f"path_{index}_{path_index}"
            params[param_name] = str(segment)
            args.append(f":{param_name}")
        raw_json = f"jsonb_extract_path({column}::jsonb, {', '.join(args)})"
        raw_value = f"jsonb_extract_path_text({column}::jsonb, {', '.join(args)})"
        normalized_value = (
            f"btrim(regexp_replace({raw_value}, "
            r"'\s+', ' ', 'g'))"
        )
        if component.get("allow_blank") is True:
            blank_param = f"blank_sentinel_{index}"
            params[blank_param] = "<blank>"
            return (
                f"CASE WHEN {raw_json} IS NULL THEN NULL "
                f"WHEN {raw_value} IS NULL OR {normalized_value} = '' THEN :{blank_param} "
                f"ELSE {normalized_value} END"
            )
        return f"NULLIF({normalized_value}, '')"
    if kind == "source_asset_kind":
        return "NULLIF(e.source_asset_kind, '')"
    if kind == "source_asset_id":
        return "NULLIF(e.source_asset_id::text, '')"
    if kind == "source_materialization_id":
        return "NULLIF(e.source_materialization_id::text, '')"
    if kind == RELATED_ENTITY_COMPONENT_KIND:
        alias = f"related_{index}"
        type_param = f"relationship_type_{index}"
        params[type_param] = component["relationship_type"]
        params.update(related_entity_params(session, project_id=_project_id(params)))
        joins.append(related_entity_join_sql(alias, relationship_type_param=type_param))
        return f"{alias}.related_entity_id"
    raise AssertionError(f"unhandled composite component kind: {kind}")


def _project_id(params: dict[str, Any]) -> uuid.UUID:
    return uuid.UUID(str(params["project_id"]))


def tenant_predicate_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


__all__ = [
    "component_expression",
    "entity_payload_hash_expression",
    "same_source_divergence_expression",
    "tenant_predicate_sql",
]
