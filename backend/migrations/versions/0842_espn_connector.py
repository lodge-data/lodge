"""The ESPN college basketball connector becomes the multi-sport ``espn`` connector.

``espn_basketball`` read one of two basketball leagues by bare slug. ``espn``
reads any ESPN league by ``sport/league`` path. Every stored row that names the
old type, league or table path is rewritten so each existing connection keeps
syncing into the tables it already wrote:

- connections, accounts and input requests: ``connector_type``; a connection's
  ``league`` gains its sport (absent meant men's college basketball).
- the connection's tables: ``source_path`` identifies a connection's table on
  every sync, so ``espn_basketball:plays`` becomes ``espn:plays:basketball``,
  ``espn_basketball:games`` becomes ``espn:games`` and
  ``espn_basketball:teams:<league>`` becomes ``espn:teams:basketball/<league>``.
  The next sync adds the new ``play_id`` and ``sport`` columns in place.
- pipeline nodes and definition version snapshots: the node's
  ``connector_type`` and any ``connector_config.league`` override; snapshot
  fingerprints are recomputed so a restored version produces nodes this code
  accepts.

Lineage edges keep the source path they were recorded with: they describe the
sync that wrote them.

The downgrade returns connections to ``espn_basketball`` and refuses, naming
them, when a connection uses something that type cannot read (another sport,
the ``dates`` games source, or a table it does not write).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

import sqlalchemy as sa
from alembic import op

revision = "0842_espn_connector"
down_revision = "0841_function_previews"
branch_labels = None
depends_on = None

OLD, NEW = "espn_basketball", "espn"
_BASKETBALL = "basketball/"
_DEFAULT_SLUG = "mens-college-basketball"
_OLD_SLUGS = ("mens-college-basketball", "womens-college-basketball")
# Settings the old connector never had, with the value that means "as before".
_NEW_SETTING_DEFAULTS = {
    "start_date": None, "end_date": None, "scoreboard_group": None, "include_plays": True,
    "incomplete_games": "fail", "player_stats_table_name": None,
    "win_probability_table_name": None, "rosters_table_name": None,
}


def _fingerprint(snapshot: dict[str, Any]) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _league_forward(config: dict[str, Any]) -> dict[str, Any]:
    slug = config.get("league") or _DEFAULT_SLUG
    return {**config, "league": f"{_BASKETBALL}{slug}"}


def _league_back(config: dict[str, Any]) -> dict[str, Any]:
    league = config.get("league")
    if league is None:
        return config
    return {**config, "league": str(league)[len(_BASKETBALL):]}


def _old_type_cannot_read(config: dict[str, Any]) -> str | None:
    """What in an ``espn`` config (connection or override) ``espn_basketball`` cannot read."""

    league = config.get("league")
    reasons = []
    if league is not None and league not in {f"{_BASKETBALL}{slug}" for slug in _OLD_SLUGS}:
        reasons.append(f"league {league}")
    if config.get("seed_mode") == "dates":
        reasons.append("the dates games source")
    reasons += [
        key for key, default in _NEW_SETTING_DEFAULTS.items()
        if config.get(key, default) not in (default, "")
    ]
    return ", ".join(reasons) or None


def _node_config(config: dict[str, Any], *, forward: bool) -> dict[str, Any]:
    updated = {**config, "connector_type": NEW if forward else OLD}
    override = config.get("connector_config")
    # An override without a league runs the connection's league, migrated with it.
    if isinstance(override, dict) and "league" in override:
        updated["connector_config"] = (
            _league_forward(override) if forward else _league_back(override)
        )
    return updated


# Every name interpolated into SQL text below is a constant of this migration;
# row values always travel as bound parameters.
def _rewrite_json_rows(
    bind, *, table: str, column: str, where: str, params: dict, rewrite: Callable,
    extra_set: str = "",
) -> None:
    rows = bind.execute(
        sa.text(f"SELECT id, {column} FROM {table} WHERE {where}"), params
    ).all()
    for row_id, value in rows:
        updated, extra = rewrite(value or {})
        bind.execute(
            sa.text(
                f"UPDATE {table} SET {column} = CAST(:value AS jsonb){extra_set} WHERE id = :id"
            ),
            {"id": row_id, "value": json.dumps(updated), **extra},
        )


def _rewrite_source_paths(bind, connector_ids: list, *, forward: bool) -> None:
    if not connector_ids:
        return
    pairs = (
        [(f"{OLD}:plays", "espn:plays:basketball"), (f"{OLD}:games", "espn:games")]
        if forward else
        [("espn:plays:basketball", f"{OLD}:plays"), ("espn:games", f"{OLD}:games")]
    )
    for old_path, new_path in pairs:
        bind.execute(
            sa.text(
                "UPDATE data_tables SET source_path = :new "
                "WHERE connector_config_id = ANY(:ids) AND source_path = :old"
            ),
            {"new": new_path, "old": old_path, "ids": connector_ids},
        )
    old_teams, new_teams = (
        (f"{OLD}:teams:", f"espn:teams:{_BASKETBALL}") if forward
        else (f"espn:teams:{_BASKETBALL}", f"{OLD}:teams:")
    )
    bind.execute(
        sa.text(
            "UPDATE data_tables SET source_path = :new || substr(source_path, :cut) "
            "WHERE connector_config_id = ANY(:ids) AND starts_with(source_path, :old)"
        ),
        {"new": new_teams, "old": old_teams, "cut": len(old_teams) + 1, "ids": connector_ids},
    )


def _migrate(bind, *, forward: bool) -> None:
    source, target = (OLD, NEW) if forward else (NEW, OLD)
    rows = bind.execute(
        sa.text("SELECT id, config_json FROM connector_configs WHERE connector_type = :type"),
        {"type": source},
    ).all()
    if not forward:
        overrides = bind.execute(
            sa.text(
                "SELECT id, config->'connector_config' FROM managed_pipeline_nodes "
                "WHERE node_type = 'connector_sync' AND config->>'connector_type' = :type"
            ),
            {"type": source},
        ).all()
        blocked = [
            f"{kind} {row_id} ({reason})"
            for kind, found in (("connection", rows), ("pipeline step", overrides))
            for row_id, config in found
            if isinstance(config, dict) and (reason := _old_type_cannot_read(config))
        ]
        if blocked:
            raise RuntimeError(
                "cannot downgrade: these use what espn_basketball cannot "
                f"read: {'; '.join(blocked)}"
            )
    for row_id, config in rows:
        updated = _league_forward(config or {}) if forward else _league_back(config or {})
        bind.execute(
            sa.text(
                "UPDATE connector_configs SET connector_type = :type, "
                "config_json = CAST(:config AS jsonb) WHERE id = :id"
            ),
            {"type": target, "config": json.dumps(updated), "id": row_id},
        )
    _rewrite_source_paths(bind, [row_id for row_id, _ in rows], forward=forward)
    for table in ("connector_accounts", "agent_input_requests"):
        bind.execute(
            sa.text(f"UPDATE {table} SET connector_type = :new WHERE connector_type = :old"),
            {"new": target, "old": source},
        )

    _rewrite_json_rows(
        bind,
        table="managed_pipeline_nodes",
        column="config",
        where="node_type = 'connector_sync' AND config->>'connector_type' = :type",
        params={"type": source},
        rewrite=lambda config: (_node_config(config, forward=forward), {}),
    )

    def snapshot(value: dict[str, Any]) -> tuple[dict[str, Any], dict]:
        nodes = []
        for node in value.get("nodes") or []:
            config = node.get("config") if isinstance(node, dict) else None
            if isinstance(config, dict) and config.get("connector_type") == source:
                node = {**node, "config": _node_config(config, forward=forward)}
            nodes.append(node)
        updated = {**value, "nodes": nodes}
        return updated, {"fingerprint": _fingerprint(updated)}

    _rewrite_json_rows(
        bind,
        table="managed_pipeline_definition_versions",
        column="snapshot",
        where=(
            "EXISTS (SELECT 1 FROM jsonb_array_elements(snapshot->'nodes') AS n "
            "WHERE n->'config'->>'connector_type' = :type)"
        ),
        params={"type": source},
        rewrite=snapshot,
        extra_set=", graph_fingerprint = :fingerprint",
    )


def upgrade() -> None:
    _migrate(op.get_bind(), forward=True)


def downgrade() -> None:
    _migrate(op.get_bind(), forward=False)
