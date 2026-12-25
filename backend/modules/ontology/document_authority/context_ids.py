"""Source-context ID helpers for document authority enrichment."""

from __future__ import annotations

from backend.modules.ontology.document_context_identifiers.types import (
    DocumentContextClaimSpec,
)
from backend.modules.ontology.identity_resolution.claims.claims import (
    extract_identifier_claims_from_source_path,
)


def source_context_ids_by_namespace(
    source_path: str | None,
    *,
    context_specs: list[DocumentContextClaimSpec],
) -> dict[str, list[str]]:
    context_ids: dict[str, set[str]] = {}
    for spec in context_specs:
        for claim in extract_identifier_claims_from_source_path(
            entity_type_name=spec.context_entity_type,
            source_path=source_path,
        ):
            if claim.namespace_name != spec.context_namespace_name:
                continue
            context_ids.setdefault(spec.context_namespace_name, set()).add(
                claim.normalized_value
            )
    return {
        namespace_name: sorted(values)
        for namespace_name, values in sorted(context_ids.items())
    }


def source_context_namespace_label(
    context_specs: list[DocumentContextClaimSpec],
) -> str | None:
    namespaces = sorted({spec.context_namespace_name for spec in context_specs})
    if not namespaces:
        return None
    if len(namespaces) == 1:
        return namespaces[0]
    return "multiple"
