"""Player box scores and win probability from an ESPN game summary.

Player stats are written long: one row per player, stat group and stat, so
every sport shares one table shape and a new sport needs no code. ESPN names
each stat (``points``, ``completions/passingAttempts``, ``saves``) and gives
its column label (``PTS``, ``C/ATT``, ``SV``); both are kept. ``value_text``
is the value exactly as ESPN shows it (``5-10``, ``+3``, ``12:31``) and
``value_number`` is the same value as a number when it is one.

Most sports carry the box score on ``boxscore.players``: per team, per stat
group, a list of column keys and each athlete's values in that order. Soccer
carries it per player on ``rosters``, each stat named with its value.

Win probability is ESPN's home-win and tie chance after each play, keyed by
the play id it follows, which joins to ``play_id`` on the plays table.

A table the caller asked for and ESPN does not have for a game raises
:class:`EspnGameError`, the same as a missing play feed.
"""

from __future__ import annotations

import re
from typing import Any, Iterator, Optional

from backend.core.connectors.sources.espn.game import EspnGameError, final_sides
from backend.core.connectors.sources.espn.leagues import League

PLAYER_STAT_COLUMNS: tuple[str, ...] = (
    "game_id",
    "league",
    "team_id",
    "athlete_id",
    "athlete_name",
    "position",
    "starter",
    "stat_group",
    "stat",
    "stat_label",
    "value_text",
    "value_number",
)
PLAYER_STAT_KEY_COLUMNS: tuple[str, ...] = ("game_id", "athlete_id", "stat_group", "stat")
WIN_PROBABILITY_COLUMNS: tuple[str, ...] = (
    "game_id",
    "league",
    "play_id",
    "feed_index",
    "home_win_probability",
    "tie_probability",
)
WIN_PROBABILITY_KEY_COLUMNS: tuple[str, ...] = ("game_id", "play_id")
#: The stat group of a sport whose box score has only one (basketball).
SINGLE_GROUP = "game"

_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")


def stat_number(text: Optional[str]) -> Optional[float]:
    """``text`` as a number when it is exactly one, else ``None``."""

    if text is None:
        return None
    stripped = text.strip().rstrip("%")
    return float(stripped) if _NUMBER.fullmatch(stripped) else None


def _athlete(raw: Any) -> tuple[Optional[str], Optional[str], Optional[str]]:
    athlete = raw if isinstance(raw, dict) else {}
    athlete_id = athlete.get("id")
    position = athlete.get("position")
    return (
        str(athlete_id) if athlete_id not in (None, "") else None,
        athlete.get("displayName") if isinstance(athlete.get("displayName"), str) else None,
        position.get("abbreviation") if isinstance(position, dict) else None,
    )


def _team_id(team_block: dict[str, Any]) -> str:
    return str((team_block.get("team") or {}).get("id") or "")


#: Stats a box score group can name in its keys but leave out of its labels
#: and values when ESPN has not computed them, each with the label it carries
#: when present. NFL preseason passing omits QBR this way.
_OMITTABLE_STATS = {"adjQBR": "QBR"}


def _present_keys(keys: list[Any], labels: list[Any]) -> list[Any]:
    """``keys`` without the omittable stats whose label the group leaves out."""

    if len(labels) >= len(keys):
        return keys
    return [key for key in keys
            if not (key in _OMITTABLE_STATS and _OMITTABLE_STATS[key] not in labels)]


def _box_score_rows(event_id: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for team_block in (payload.get("boxscore") or {}).get("players") or []:
        team_id = _team_id(team_block)
        for group in team_block.get("statistics") or []:
            keys = group.get("keys") or group.get("names") or group.get("labels") or []
            labels = group.get("labels") or keys
            keys = _present_keys(keys, labels)
            name = group.get("name") or group.get("type") or SINGLE_GROUP
            for entry in group.get("athletes") or []:
                values = entry.get("stats") or []
                if not values:
                    continue  # did not play
                if len(values) != len(keys):
                    raise EspnGameError(
                        event_id,
                        f"a {name!r} box score row has {len(values)} values for {len(keys)} stats",
                    )
                athlete_id, athlete_name, position = _athlete(entry.get("athlete"))
                if athlete_id is None:
                    raise EspnGameError(event_id, f"a {name!r} box score row has no athlete id")
                for index, value in enumerate(values):
                    text = value if isinstance(value, str) else None
                    yield {
                        "team_id": team_id,
                        "athlete_id": athlete_id,
                        "athlete_name": athlete_name,
                        "position": position,
                        "starter": entry.get("starter"),
                        "stat_group": name,
                        "stat": str(keys[index]),
                        "stat_label": str(labels[index]) if index < len(labels) else None,
                        "value_text": text,
                        "value_number": stat_number(text),
                    }


def _roster_rows(event_id: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for team_block in payload.get("rosters") or []:
        team_id = _team_id(team_block)
        for entry in team_block.get("roster") or []:
            athlete_id, athlete_name, _ = _athlete(entry.get("athlete"))
            if athlete_id is None:
                raise EspnGameError(event_id, "a roster entry has no athlete id")
            position = entry.get("position")
            position = position.get("abbreviation") if isinstance(position, dict) else None
            for stat in entry.get("stats") or []:
                if not isinstance(stat, dict) or not stat.get("name"):
                    raise EspnGameError(event_id, f"athlete {athlete_id} has an unnamed stat")
                value = stat.get("value")
                text = stat.get("displayValue")
                yield {
                    "team_id": team_id,
                    "athlete_id": athlete_id,
                    "athlete_name": athlete_name,
                    "position": position,
                    "starter": entry.get("starter"),
                    "stat_group": SINGLE_GROUP,
                    "stat": str(stat["name"]),
                    "stat_label": stat.get("abbreviation"),
                    "value_text": text if isinstance(text, str) else None,
                    "value_number": (
                        float(value) if isinstance(value, (int, float))
                        and not isinstance(value, bool) else stat_number(text)
                    ),
                }


#: Where a sport's player stats live when not on ``boxscore.players``.
_STAT_ROWS_BY_SPORT = {"soccer": _roster_rows}


def player_stat_rows(
    event_id: str, payload: dict[str, Any], league: League
) -> list[dict[str, Any]]:
    """One row per player, stat group and stat for a final game."""

    sides = final_sides(event_id, payload, league)
    team_ids = {sides["home"]["id"], sides["away"]["id"]}
    source = _STAT_ROWS_BY_SPORT.get(league.sport, _box_score_rows)
    rows = []
    seen: set[tuple[str, ...]] = set()
    for row in source(event_id, payload):
        if row["team_id"] not in team_ids:
            raise EspnGameError(event_id, f"a box score names unknown team {row['team_id']!r}")
        key = (row["athlete_id"], row["stat_group"], row["stat"])
        if key in seen:
            raise EspnGameError(
                event_id, f"athlete {key[0]} has stat {key[2]!r} twice in group {key[1]!r}"
            )
        seen.add(key)
        rows.append({"game_id": event_id, "league": league.slug, **row})
    if not rows:
        raise EspnGameError(event_id, "ESPN has no player box score for this game")
    return [{column: row[column] for column in PLAYER_STAT_COLUMNS} for row in rows]


def win_probability_rows(
    event_id: str, payload: dict[str, Any], league: League
) -> list[dict[str, Any]]:
    """ESPN's home-win and tie probability after each play of a final game."""

    final_sides(event_id, payload, league)
    points = payload.get("winprobability")
    if not isinstance(points, list) or not points:
        raise EspnGameError(event_id, "ESPN has no win probability for this game")
    rows = []
    seen: set[str] = set()
    for feed_index, point in enumerate(points):
        play_id = point.get("playId") if isinstance(point, dict) else None
        if play_id in (None, ""):
            raise EspnGameError(event_id, f"win probability point {feed_index} names no play")
        play_id = str(play_id)
        if play_id in seen:
            raise EspnGameError(event_id, f"win probability repeats play {play_id}")
        seen.add(play_id)
        home, tie = point.get("homeWinPercentage"), point.get("tiePercentage", 0.0)
        for what, value in (("home win", home), ("tie", tie)):
            numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
            if not numeric or not 0 <= value <= 1:
                raise EspnGameError(
                    event_id, f"play {play_id} has a {what} probability of {value!r}"
                )
        rows.append({
            "game_id": event_id,
            "league": league.slug,
            "play_id": play_id,
            "feed_index": feed_index,
            "home_win_probability": float(home),
            "tie_probability": float(tie),
        })
    return rows


__all__ = [
    "PLAYER_STAT_COLUMNS",
    "PLAYER_STAT_KEY_COLUMNS",
    "WIN_PROBABILITY_COLUMNS",
    "WIN_PROBABILITY_KEY_COLUMNS",
    "player_stat_rows",
    "stat_number",
    "win_probability_rows",
]
