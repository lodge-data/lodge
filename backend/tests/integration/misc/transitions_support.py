"""The two ways an app derives transfers from a roster history, and their requests.

``row_events_and_rates`` is a line-for-line port of the per-row derivation an
App Workspace app ran in the browser over every row of two seasons.
``transition_events_and_rates`` derives the same events and rates from the
transitions projection. The tests assert the two agree exactly.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from backend.models.projects.projects import Project
from backend.tests.integration.modeling.transitions_dataset import (
    POSITIONS,
    PROPERTIES,
    SEASONS,
    Dataset,
    Stint,
    generate,
    publish,
    republish,
    season_window,
)

URL = "/api/ontology/entities/timeseries-snapshot/batch"


def post(client: TestClient, project: Project, body: dict[str, Any], headers=None):
    return client.post(
        URL, params={"project_id": str(project.id)}, json=body, headers=headers or {}
    )


# The app's own buckets: share of team minutes, and a two-point change in it.
SHARE_BUCKETS = [(0.05, "under 5%"), (0.10, "5 to 10%"), (0.15, "10 to 15%")]
SHARE_TOP = "15% and up"

# ---------------------------------------------------------------------------
# The per-row method: every player's row of each season, one read per position.
# ---------------------------------------------------------------------------


def row_read_body(gender: str, season: str, position: str, wire: str = "objects") -> dict[str, Any]:
    window = season_window(season)
    return {
        "entity_ids": [],
        "cohort": {
            "entity_type": "person",
            "prop": [],
            "group_filters": {
                "sp_gender": [gender],
                "sp_season": [season],
                "sp_position": [position],
            },
            "fields": [],
            "view": "summary",
            "limit": 10_000,
            "cursor": None,
        },
        "as_of": window["end"],
        "include_snapshot": False,
        "property_names": PROPERTIES,
        "history_summary": {
            "start": window["start"],
            "end": window["end"],
            "anchor_property": "sp_season",
            "group_by": ["sp_team_id", "sp_season", "sp_gender", "sp_position"],
            "timestamp_mode": "none",
            "include_source_refs": False,
            "wire_format": wire,
            "value_fields": ["last"],
            "windows": [window],
        },
    }


def read_rows(client: TestClient, project: Project, gender: str, season: str, headers=None):
    """The rows of one gender and season exactly as the app kept them (first row per key wins)."""

    rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for position in POSITIONS:
        response = post(client, project, row_read_body(gender, season, position), headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["has_more"] is False
        for item in body["items"]:
            entity_id = item["entity_id"]
            name = item["entity"]["canonical_name"]
            for summary in item["summaries"]:
                values = {
                    name_: summary["group"][name_]
                    if name_ in summary["group"]
                    else (summary["values"].get(name_) or {}).get("last")
                    for name_ in PROPERTIES
                }
                if (
                    values["sp_gender"] != gender
                    or values["sp_season"] != season
                    or values["sp_position"] != position
                ):
                    continue
                assert summary["observation_count"] == 1
                team = _text(values["sp_team_id"])
                if team is None:
                    continue
                key = (entity_id, season, team)
                rows.setdefault(
                    key,
                    {
                        "player_id": entity_id,
                        "name": name,
                        "team_id": team,
                        "season": season,
                        "position": position,
                        "class_year": _text(values["sp_class_year"]),
                        "minutes_share": values["sp_minutes_share"],
                        "first_game": _text(values["sp_first_game"]),
                        "last_game": _text(values["sp_last_game"]),
                    },
                )
    return list(rows.values())


def share_bucket(share: float) -> str:
    for edge, label in SHARE_BUCKETS:
        if share < edge:
            return label
    return SHARE_TOP


def role_change(before: float | None, now: float) -> str:
    if before is None:
        return "prior role unavailable"
    if now - before <= -0.02:
        return "role shrank"
    if now - before >= 0.02:
        return "role grew"
    return "role steady"


def row_events_and_rates(rows: list[dict[str, Any]], gender: str):
    """Port of the app's per-row ``transfersFrom``: adjacent rows of each player."""

    by_player: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_player.setdefault(row["player_id"], []).append(row)
    events: list[tuple[Any, ...]] = []
    counts: dict[tuple[Any, ...], list[int]] = {}
    for seasons in by_player.values():
        seasons.sort(key=lambda row: (row["season"], row["first_game"] or ""))
        for index in range(1, len(seasons)):
            before, after = seasons[index - 1], seasons[index]
            gap = int(after["season"][:4]) - int(before["season"][:4])
            if gap < 0 or gap > 1:
                continue
            last, first = before["last_game"], after["first_game"]
            if not last or not first or last >= first:
                continue
            share = before["minutes_share"]
            prior = [
                row
                for row in seasons[: index - 1]
                if int(row["season"][:4]) == int(before["season"][:4]) - 1
            ]
            prior_share = prior[-1]["minutes_share"] if prior else None
            role = None if share is None else role_change(prior_share, share)
            if before["team_id"] != after["team_id"]:
                events.append(
                    (
                        after["player_id"],
                        after["name"],
                        gender,
                        after["position"] or before["position"],
                        after["class_year"],
                        before["team_id"],
                        before["season"],
                        after["team_id"],
                        after["season"],
                        before["minutes_share"],
                        after["minutes_share"],
                        role,
                    )
                )
            if gap != 1 or share is None or role is None or not before["class_year"]:
                continue
            key = (before["position"], before["class_year"], share_bucket(share), role)
            slot = counts.setdefault(key, [0, 0])
            slot[0] += 1
            if before["team_id"] != after["team_id"]:
                slot[1] += 1
    return sorted(events, key=repr), sorted(
        (key, players, moved) for key, (players, moved) in counts.items()
    )


def row_league_counts(rows: list[dict[str, Any]]) -> dict[tuple[str, str, str], int]:
    counts: dict[tuple[str, str, str], int] = {}
    for row in rows:
        key = (row["team_id"], row["season"], row["position"])
        counts[key] = counts.get(key, 0) + 1
    return counts


def row_prior_shares(rows: list[dict[str, Any]], season: str) -> dict[str, float | None]:
    """Port of the app's prior-share lookup: the previous season's row that ended last."""

    previous = SEASONS[SEASONS.index(season) - 1]
    by_player: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row["season"] == previous:
            by_player.setdefault(row["player_id"], []).append(row)
    current = {row["player_id"] for row in rows if row["season"] == season}
    result: dict[str, float | None] = {}
    for player in current:
        candidates = by_player.get(player)
        if not candidates:
            continue
        latest = sorted(candidates, key=lambda row: (row["last_game"] or "", row["team_id"]))[-1]
        result[player] = latest["minutes_share"]
    return result


# ---------------------------------------------------------------------------
# The transitions projection.
# ---------------------------------------------------------------------------


def transitions_body(
    gender: str,
    seasons: list[str],
    *,
    rows: str = "moves",
    count_by: list[dict[str, Any]] | None = None,
    order_by: str = "start",
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    windows = [season_window(season) for season in seasons]
    transitions: dict[str, Any] = {
        "dimension": "sp_team_id",
        "sequence": {"start": "sp_first_game", "end": "sp_last_game"},
        "values": ["sp_position", "sp_class_year", "sp_minutes_share"],
        "order_by": order_by,
        "count_by": count_by if count_by is not None else rate_count_by(),
        "rows": rows,
        "cursor": cursor,
    }
    if limit is not None:
        transitions["limit"] = limit
    return {
        "entity_ids": [],
        "cohort": {
            "entity_type": "person",
            "prop": [],
            "group_filters": {"sp_gender": [gender], "sp_position": POSITIONS},
            "fields": [],
            "view": "summary",
            "limit": 10_000,
            "cursor": None,
        },
        "as_of": windows[-1]["end"],
        "include_snapshot": False,
        "property_names": PROPERTIES,
        "history_summary": {
            "start": windows[0]["start"],
            "end": windows[-1]["end"],
            "anchor_property": "sp_season",
            "group_by": ["sp_team_id", "sp_gender", "sp_position"],
            "timestamp_mode": "none",
            "include_source_refs": False,
            "wire_format": "compact",
            "value_fields": ["first", "last"],
            "windows": windows,
            "projection": {"transitions": transitions},
        },
    }


def rate_count_by() -> list[dict[str, Any]]:
    # First containing bin wins, so upper edges alone reproduce the app's buckets.
    share_bins: list[dict[str, Any]] = [{"key": label, "lt": edge} for edge, label in SHARE_BUCKETS]
    share_bins.append({"key": SHARE_TOP})
    return [
        {"field": "sp_position"},
        {"field": "sp_class_year"},
        {"field": "sp_minutes_share", "bins": share_bins},
        {
            "field": "sp_minutes_share",
            "change": True,
            "bins": [
                {"key": "role shrank", "lte": -0.02},
                {"key": "role grew", "gte": 0.02},
                {"key": "role steady"},
            ],
        },
    ]


def read_transitions(client: TestClient, project: Project, body: dict[str, Any], headers=None):
    """Every page of one transitions read, merged; returns the first page with all rows."""

    pages = []
    while True:
        response = post(client, project, body, headers)
        if response.status_code == 503:
            detail = response.json().get("detail")
            if isinstance(detail, dict) and detail.get("code") == "summary_projection_warming":
                response = post(client, project, body, headers)
        assert response.status_code == 200, response.text
        page = response.json()["summary_transitions"]
        pages.append(page)
        if not page["has_more"]:
            break
        body = {**body}
        transitions = body["history_summary"]["projection"]["transitions"]
        body["history_summary"] = {
            **body["history_summary"],
            "projection": {"transitions": {**transitions, "cursor": page["next_cursor"]}},
        }
    merged = dict(pages[0])
    merged["rows"] = [row for page in pages for row in page["rows"]]
    assert len(merged["rows"]) == merged["row_count"]
    return merged


def transition_events_and_rates(result: dict[str, Any], gender: str):
    columns = result["row_columns"]
    windows = result["windows"]
    events = []
    for raw in result["rows"]:
        row = dict(zip(columns, raw, strict=True))
        if row["outcome"] != "moved":
            continue
        position, class_year, share = row["from_values"]
        to_position, to_class, to_share = row["to_values"]
        prior_share = row["prior_values"][2] if row["prior_values"] is not None else None
        events.append(
            (
                row["entity_id"],
                row["name"],
                gender,
                to_position or position,
                _text(to_class),
                row["from_group"],
                windows[row["from_window"]],
                row["to_group"],
                windows[row["to_window"]],
                share,
                to_share,
                None if share is None else role_change(prior_share, share),
            )
        )
    counts: dict[tuple[Any, ...], list[int]] = {}
    for _pair, keys, _present, moved, stayed, _departed, _unsequenced in result["counts"]:
        position, class_year, bucket, role = keys
        if not _text(class_year) or bucket is None:
            continue
        key = (position, class_year, bucket, role or "prior role unavailable")
        slot = counts.setdefault(key, [0, 0])
        slot[0] += moved + stayed
        slot[1] += moved
    return sorted(events, key=repr), sorted(
        (key, players, moved) for key, (players, moved) in counts.items() if players
    )


def transition_league_counts(result: dict[str, Any]) -> dict[tuple[str, str, str], int]:
    windows = result["windows"]
    return {
        (team, windows[window], position): memberships
        for window, (team, position), memberships, _entities in result["membership_counts"]
    }


def transition_prior_shares(result: dict[str, Any], season: str) -> dict[str, float | None]:
    columns = result["row_columns"]
    windows = result["windows"]
    shares = {}
    for raw in result["rows"]:
        row = dict(zip(columns, raw, strict=True))
        if windows[row["to_window"]] == season and row["from_window"] != row["to_window"]:
            shares[row["entity_id"]] = row["from_values"][2]
    return shares


def _text(value: Any) -> str | None:
    return None if value is None or value == "" else str(value)


__all__ = [
    "post",
    "Dataset",
    "POSITIONS",
    "Stint",
    "PROPERTIES",
    "SEASONS",
    "URL",
    "generate",
    "publish",
    "read_rows",
    "read_transitions",
    "republish",
    "row_events_and_rates",
    "row_league_counts",
    "row_prior_shares",
    "row_read_body",
    "transition_events_and_rates",
    "transition_league_counts",
    "transition_prior_shares",
    "transitions_body",
]
