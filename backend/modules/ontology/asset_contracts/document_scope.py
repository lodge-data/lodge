"""Explicit document extraction type scope; absence never grants extraction."""

from __future__ import annotations

from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.modules.ontology.asset_contracts.not_set_up import (
    UNCONFIGURED_DOCUMENT_REASON,
    is_not_set_up,
)
from backend.modules.ontology.asset_contracts.utils import _contract_mode_from_policy_row


def is_unconfigured_document(contract) -> bool:
    """True when the only thing a document's contract lacks is any extraction setup."""
    return contract.source_asset_kind == "document" and is_not_set_up(
        contract.source_asset_kind, contract.blocking_errors
    )


def configuration_errors(row: OntologyProjectionPolicy | None) -> tuple[str, ...]:
    mode = _contract_mode_from_policy_row(row)
    if row is None or mode is None:
        return (UNCONFIGURED_DOCUMENT_REASON,)
    if mode == "disabled":
        return ()
    metadata = row.metadata_json or {}
    errors: list[str] = []
    scopes = [("entity", "object")]
    if mode == "entities_and_relationships":
        scopes.append(("relationship", "relationship"))
    for key, label in scopes:
        scope = metadata.get(f"{key}_type_scope")
        values = metadata.get(f"allowed_{key}_types")
        selected = (
            isinstance(values, list)
            and bool(values)
            and all(
                isinstance(value, str) and value.strip() and value.strip() != "*"
                for value in values
            )
        )
        if scope == "unbounded":
            if values:
                errors.append(f"Unbounded {label} extraction cannot also restrict selected types.")
        elif scope in (None, "selected") and selected:
            continue
        else:
            errors.append(
                f"Select allowed {label} types or explicitly choose unbounded extraction."
            )
    return tuple(errors)
