"""Branch-scoped project resources change-tracked without an asset kind.

The write guard records a ledger change only for a kind it can name, and it
names kinds through the asset registry. These tables hold authored project
resources the registry does not list, so before they were named here a
branch-created row never reached the ledger: no commit could carry it, and the
merge purge deleted it with the rest of the branch.

Each entry maps a table to the ledger ``resource_kind`` its rows are recorded
under, the column that names a row in the changes view (``None`` when the
resource is a per-project singleton), and the label used when it has no name.
``merge_authored`` promotes these kinds.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AuthoredKind:
    kind: str
    name_column: str | None
    display_name: str


AUTHORED_KINDS: dict[str, AuthoredKind] = {
    "functions": AuthoredKind("function", "name", "Function"),
    "operational_rules": AuthoredKind("operational_rule", "name", "Operational rule"),
    "site_model_versions": AuthoredKind("site_model", "name", "Site model"),
    "ontology_schemas": AuthoredKind("ontology_schema", None, "Ontology schema"),
}

__all__ = ["AUTHORED_KINDS", "AuthoredKind"]
