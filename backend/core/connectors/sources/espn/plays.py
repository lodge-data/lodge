"""ESPN game summary -> one row per play, in any sport ESPN has a play feed for.

Plays carry only a team id, so the team names come from the competitors in
the header. Every row has the shared columns below, then the sport's own
columns (:mod:`.sport_plays`). A table holds one sport, so its columns are
fixed for its life.

A game's plays are accepted only when the game is final and the feed reaches
the final score without passing it, so a feed that stops short raises
:class:`EspnGameError` rather than landing half a game. ``clock_seconds`` is
the seconds on ESPN's clock display: time left in basketball and football,
time elapsed in hockey, empty in baseball.
"""

from __future__ import annotations

from typing import Any

from backend.core.connectors.sources.espn.game import (
    EspnGameError,
    clock_seconds,
    final_sides,
    whole_number,
)
from backend.core.connectors.sources.espn.leagues import League
from backend.core.connectors.sources.espn.sport_plays import SPORT_PLAYS, SportPlays

COMMON_PLAY_COLUMNS: tuple[str, ...] = (
    "game_id",
    "sequence",
    "feed_index",
    "play_id",
    "period",
    "clock_display",
    "clock_seconds",
    "team_id",
    "team_name",
    "home_team_id",
    "home_team_name",
    "away_team_id",
    "away_team_name",
    "type_text",
    "text",
    "scoring_play",
    "score_value",
    "home_score",
    "away_score",
    "league",
)


def sport_plays(league: League) -> SportPlays:
    try:
        return SPORT_PLAYS[league.sport]
    except KeyError:
        raise ValueError(f"ESPN publishes no play-by-play for {league.sport}") from None


def play_columns(league: League) -> tuple[str, ...]:
    """The plays table columns for ``league``'s sport, in order."""

    return COMMON_PLAY_COLUMNS + sport_plays(league).extra_columns


def play_key_columns(league: League) -> tuple[str, ...]:
    return sport_plays(league).key_columns


def _clock(event_id: str, play: dict[str, Any], required: bool) -> tuple[Any, Any]:
    display = (play.get("clock") or {}).get("displayValue")
    if not isinstance(display, str):
        if required:
            raise EspnGameError(event_id, f"play {play.get('id')!r} has no game clock")
        return None, None
    try:
        return display, clock_seconds(display)
    except ValueError as exc:
        raise EspnGameError(event_id, f"play {play.get('id')!r}: {exc}") from None


def plays_rows(event_id: str, payload: dict[str, Any], league: League) -> list[dict[str, Any]]:
    """Flatten a final game's summary into one row per play."""

    sport = sport_plays(league)
    sides = final_sides(event_id, payload, league)
    home, away = sides["home"], sides["away"]
    names = {home["id"]: home["name"], away["id"]: away["name"]}

    rows: list[dict[str, Any]] = []
    for feed_index, play in enumerate(sport.raw_plays(event_id, payload)):
        if not isinstance(play, dict):
            raise EspnGameError(event_id, "a play entry is not an object")
        label = f"play {play.get('id')!r}"
        play_id = play.get("id")
        if play_id is None or play_id == "":
            raise EspnGameError(event_id, f"the play at feed position {feed_index} has no id")
        team_id = (play.get("team") or {}).get("id") or sport.fallback_team_id(play)
        team_id = str(team_id) if team_id is not None else None
        if team_id is not None and team_id not in names:
            raise EspnGameError(event_id, f"{label} names unknown team {team_id}")
        display, seconds = _clock(event_id, play, sport.clock_required)
        score_value = play.get("scoreValue")
        rows.append(
            {
                "game_id": event_id,
                "sequence": whole_number(event_id, f"{label} sequenceNumber",
                                         play.get("sequenceNumber")),
                # ESPN feed order: sequence numbers are not always in it, and a
                # table keeps no row order.
                "feed_index": feed_index,
                "play_id": str(play_id),
                "period": whole_number(event_id, f"{label} period",
                                       (play.get("period") or {}).get("number")),
                "clock_display": display,
                "clock_seconds": seconds,
                "team_id": team_id,
                "team_name": names.get(team_id),
                "home_team_id": home["id"],
                "home_team_name": home["name"],
                "away_team_id": away["id"],
                "away_team_name": away["name"],
                "type_text": (play.get("type") or {}).get("text"),
                "text": play.get("text"),
                "scoring_play": bool(play.get("scoringPlay")),
                "score_value": (
                    None if score_value is None
                    else whole_number(event_id, f"{label} scoreValue", score_value)
                ),
                "home_score": whole_number(event_id, f"{label} homeScore", play.get("homeScore")),
                "away_score": whole_number(event_id, f"{label} awayScore", play.get("awayScore")),
                "league": league.slug,
                **sport.extra(play),
            }
        )
    _check_unique(event_id, rows, sport.key_columns)
    _check_reaches_final(event_id, rows, (home["score"], away["score"]))
    return rows


def _check_reaches_final(event_id: str, rows: list[dict[str, Any]], final: tuple[int, int]):
    """Refuse a feed that never reaches the final score, or runs past it.

    Neither feed order nor sequence order reliably ends on the final play:
    ESPN appends late corrections after "End of Game" carrying the running
    score of the moment they describe. So completeness is that some play
    shows the final score and no play shows more than it on either side.
    """

    scores = {(row["home_score"], row["away_score"]) for row in rows}
    over = [s for s in scores if s[0] > final[0] or s[1] > final[1]]
    if final in scores and not over:
        return
    last = rows[-1]
    reason = (
        f"a play shows {over[0][0]}-{over[0][1]} (home-away), past the final score"
        if over else
        f"no play reaches the final score, the feed ends at "
        f"{last['home_score']}-{last['away_score']} (home-away)"
    )
    raise EspnGameError(
        event_id,
        f"the play-by-play is incomplete: {reason} {final[0]}-{final[1]}",
    )


def _check_unique(event_id: str, rows: list[dict[str, Any]], key: tuple[str, ...]) -> None:
    seen = {tuple(row[column] for column in key) for row in rows}
    if len(seen) != len(rows):
        what = "sequence number" if "sequence" in key else "play id"
        raise EspnGameError(event_id, f"the play-by-play repeats a {what}")


__all__ = ["COMMON_PLAY_COLUMNS", "play_columns", "play_key_columns", "plays_rows"]
