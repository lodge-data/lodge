"""Stored composite keys say what they match: relabel unconfined source_asset keys.

Until now a hand-declared composite key defaulted to ``scope: "source_asset"``,
but for a key without a tabular-mapping source nothing confined it to one
source: the SQL source predicate applies only to mapping-compiled keys, and the
key's value held no source component. Such a key already matched entities
across every source, while its label said the opposite.

The normalizer now makes ``source_asset`` true by adding a ``source_asset_id``
component. Applied to these stored keys, that would quietly stop the
cross-source matching they perform today, so they are relabelled ``project``,
the scope they already behave as. Matching is unchanged for every key:

* unconfined declared keys: ``source_asset`` -> ``project`` (no SQL predicate
  applied before or after, no source component before or after);
* source_asset keys already confined by a tabular-mapping datatable or a
  per-source component gain an explicit ``source_asset_id`` component, which
  confines nothing further.

Data only, row by row, so no lock is held beyond one contract row's update.
The downgrade leaves the rows as they are: the old release reads both forms.
"""

import json
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0787"
down_revision = "0786"
branch_labels = None
depends_on = None

_CONFINING_KINDS = {"source_asset_id", "source_materialization_id", "source_locator"}


def _rewrite_key(key: Any) -> Any:
    if not isinstance(key, dict):
        return key
    scope = str(key.get("scope") or "source_asset").strip().lower()
    if scope != "source_asset":
        return key
    components = key.get("components")
    if not isinstance(components, list):
        return key
    kinds = {str(c.get("kind") or "") for c in components if isinstance(c, dict)}
    if "source_asset_id" in kinds:
        return key
    source = key.get("source") if isinstance(key.get("source"), dict) else {}
    tabular_confined = source.get("kind") == "tabular_mapping" and bool(source.get("datatable_id"))
    if tabular_confined or kinds & _CONFINING_KINDS:
        return {**key, "components": [{"kind": "source_asset_id"}, *components]}
    return {**key, "scope": "project"}


def rewrite_composite_key_config(config: Any) -> Any:
    if not isinstance(config, dict) or not isinstance(config.get("keys"), list):
        return config
    return {**config, "keys": [_rewrite_key(key) for key in config["keys"]]}


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT id, composite_key_config FROM entity_resolution_contracts "
            "WHERE jsonb_typeof(composite_key_config -> 'keys') = 'array' "
            "AND jsonb_array_length(composite_key_config -> 'keys') > 0"
        )
    ).all()
    for row in rows:
        rewritten = rewrite_composite_key_config(row.composite_key_config)
        if rewritten == row.composite_key_config:
            continue
        bind.execute(
            sa.text(
                "UPDATE entity_resolution_contracts "
                "SET composite_key_config = CAST(:config AS jsonb) WHERE id = :id"
            ),
            {"config": json.dumps(rewritten), "id": row.id},
        )


def downgrade() -> None:
    pass
