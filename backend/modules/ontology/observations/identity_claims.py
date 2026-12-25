"""Identifier claims that let several tables describe the same live objects.

A tabular mapping's identity columns are scoped to its own table, so a second
table about the same machines (a transform's output, say) would mint a second
set of entities. A feed whose identity is a real-world key declares it as an
entity-unique claim in a namespace; any other mapping that declares the same
claim attaches its rows to the entities the feed already made.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, or_, select

from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.modules.ontology.identity_resolution.types import normalize_namespace_name
from backend.modules.ontology.identity_resolution.types_constants import (
    IDENTIFIER_ROLE_ENTITY_UNIQUE,
)


def entity_unique_claims(namespace: str, column: str) -> dict[str, Any]:
    """The ``identity_resolution`` mapping block for one entity-unique key."""

    return {
        "identifier_claims": [
            {
                "namespace": normalize_namespace_name(namespace),
                "column": column,
                "role": IDENTIFIER_ROLE_ENTITY_UNIQUE,
            }
        ]
    }


def ensure_claim_namespaces(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    identity_resolution: dict[str, Any] | None,
    description: str,
) -> None:
    """Register each namespace the claims name, unless the tenant already has it."""

    names = sorted(
        {
            normalize_namespace_name(str(claim.get("namespace") or ""))
            for claim in (identity_resolution or {}).get("identifier_claims") or []
        }
    )
    if not names:
        return
    known = set(
        session.exec(
            select(IdentityNamespace.name)
            .where(col(IdentityNamespace.name).in_(names))
            .where(
                or_(
                    col(IdentityNamespace.tenant_id).is_(None),
                    col(IdentityNamespace.tenant_id) == tenant_id,
                )
            )
        ).all()
    )
    for name in names:
        if name in known:
            continue
        session.add(
            IdentityNamespace(
                tenant_id=tenant_id,
                name=name,
                display_name=name.replace("_", " ").capitalize(),
                description=description,
                value_kind="string",
                metadata_json={"source": "observation_feed"},
            )
        )
    session.flush()


__all__ = ["ensure_claim_namespaces", "entity_unique_claims"]
