"""How each sport's play-by-play is laid out in an ESPN game summary.

Every sport shares the play fields :mod:`.plays` reads (id, sequence number,
period, clock, team, type, text, running score). What differs, and lives
here, is where the plays are, which extra columns they carry, which columns
key a play, and whether ESPN always gives a clock:

* **basketball**: a flat ``plays`` list. A field-goal attempt carries where it
  was taken from: ``shot_x`` across the court (0-50 ft, 25 is the basket) and
  ``shot_y`` out from the baseline of the basket attacked (0-47 ft). ESPN gives
  every other play, free throws included, a placeholder or a sentinel, so those
  rows hold null. The clock counts down.
* **football**: plays nested in ``drives.previous``, each carrying its drive and
  the down, distance and field position it started from. A play names the
  offense on ``start.team`` rather than ``team``. Timeouts and period ends
  share the sequence number of the play before them, so a play is keyed by
  ESPN's play id. The clock counts down.
* **baseball**: a flat, pitch-level ``plays`` list with no game clock.
  Sequence numbers restart at every at-bat, so a play is keyed by ESPN's play
  id; the half inning, count, pitch and batted-ball fields come along.
* **hockey**: a flat ``plays`` list. ESPN marks every hockey play a shooting
  play, so that flag is not kept; instead every event (shot, hit, faceoff,
  giveaway) carries where on the rink it happened, ``rink_x``/``rink_y`` in
  feet from center ice (``|x| <= 100``, ``|y| <= 42.5``), null when ESPN gives
  none. The clock counts up.

Soccer summaries have no play feed (key events and commentary only), so no
soccer entry exists and :mod:`.source` refuses a plays table for soccer.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Optional

from backend.core.connectors.sources.espn.game import EspnGameError

# ESPN marks "no location" with large negative sentinels.
_BASKETBALL_X = (0.0, 50.0)
_BASKETBALL_Y = (0.0, 47.0)
_RINK_X = (-100.0, 100.0)
_RINK_Y = (-42.5, 42.5)


@dataclass(frozen=True)
class SportPlays:
    """How one sport's plays are found and widened into rows."""

    extra_columns: tuple[str, ...]
    key_columns: tuple[str, ...]
    #: Whether every play must carry a game clock.
    clock_required: bool
    raw_plays: Callable[[str, dict[str, Any]], list[dict[str, Any]]]
    extra: Callable[[dict[str, Any]], dict[str, Any]]
    #: The team a play belongs to when ``play.team`` does not name it.
    fallback_team_id: Callable[[dict[str, Any]], Any] = lambda play: None


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _point(raw: Any, x_range: tuple[float, float], y_range: tuple[float, float]):
    if not isinstance(raw, dict):
        return None, None
    x, y = _number(raw.get("x")), _number(raw.get("y"))
    if x is None or y is None:
        return None, None
    if not (x_range[0] <= x <= x_range[1] and y_range[0] <= y <= y_range[1]):
        return None, None
    return x, y


def _text(raw: Any, field: str = "text") -> Optional[str]:
    if isinstance(raw, dict):
        value = raw.get(field)
        return value if isinstance(value, str) else None
    return raw if isinstance(raw, str) else None


def _flat_plays(event_id: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    plays = payload.get("plays")
    if not isinstance(plays, list) or not plays:
        raise EspnGameError(event_id, "ESPN has no play-by-play for this game")
    return plays


def basketball_shot(play: dict[str, Any]) -> tuple[Optional[float], Optional[float]]:
    """Where a field-goal attempt was taken from, or ``(None, None)``."""

    if not play.get("shootingPlay") or "FreeThrow" in str(_text(play.get("type")) or ""):
        return None, None
    return _point(play.get("coordinate"), _BASKETBALL_X, _BASKETBALL_Y)


def _basketball_extra(play: dict[str, Any]) -> dict[str, Any]:
    shot_x, shot_y = basketball_shot(play)
    return {"shooting_play": bool(play.get("shootingPlay")), "shot_x": shot_x, "shot_y": shot_y}


def _football_plays(event_id: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    drives = (payload.get("drives") or {}).get("previous")
    if not isinstance(drives, list) or not drives:
        raise EspnGameError(event_id, "ESPN has no drive-by-drive play-by-play for this game")
    plays: list[dict[str, Any]] = []
    for drive_index, drive in enumerate(drives):
        if not isinstance(drive, dict) or not isinstance(drive.get("plays"), list):
            raise EspnGameError(event_id, f"drive {drive_index} has no play list")
        for play in drive["plays"]:
            if not isinstance(play, dict):
                raise EspnGameError(event_id, "a play entry is not an object")
            plays.append({**play, "_drive_id": drive.get("id"), "_drive_index": drive_index})
    if not plays:
        raise EspnGameError(event_id, "ESPN has no play-by-play for this game")
    return plays


def _football_extra(play: dict[str, Any]) -> dict[str, Any]:
    start = (play.get("start") or {}) if isinstance(play.get("start"), dict) else {}
    end = (play.get("end") or {}) if isinstance(play.get("end"), dict) else {}
    drive_id = play.get("_drive_id")
    return {
        "drive_id": str(drive_id) if drive_id is not None else None,
        "drive_index": play.get("_drive_index"),
        "offense_team_id": _id((start.get("team") or {}).get("id")),
        "down": _int_or_none(start.get("down")),
        "distance": _int_or_none(start.get("distance")),
        "yard_line": _int_or_none(start.get("yardLine")),
        "yards_to_endzone": _int_or_none(start.get("yardsToEndzone")),
        "down_distance_text": _text(start, "downDistanceText"),
        "possession_text": _text(start, "possessionText"),
        "end_yard_line": _int_or_none(end.get("yardLine")),
        "stat_yardage": _int_or_none(play.get("statYardage")),
        "scoring_type": _text(play.get("scoringType"), "name"),
        "is_turnover": bool(play.get("isTurnover")),
        "is_penalty": bool(play.get("isPenalty")),
    }


def _baseball_extra(play: dict[str, Any]) -> dict[str, Any]:
    count = (play.get("resultCount") or {}) if isinstance(play.get("resultCount"), dict) else {}
    pitch_x, pitch_y = _point(play.get("pitchCoordinate"), (-1e6, 1e6), (-1e6, 1e6))
    hit_x, hit_y = _point(play.get("hitCoordinate"), (-1e6, 1e6), (-1e6, 1e6))
    half = _text(play.get("period"), "type")
    return {
        "half_inning": half.lower() if half else None,
        "at_bat_id": _id(play.get("atBatId")),
        "at_bat_pitch_number": _int_or_none(play.get("atBatPitchNumber")),
        "outs": _int_or_none(play.get("outs")),
        "balls": _int_or_none(count.get("balls")),
        "strikes": _int_or_none(count.get("strikes")),
        "pitch_type": _text(play.get("pitchType")),
        "pitch_velocity": _number(play.get("pitchVelocity")),
        "pitch_x": pitch_x,
        "pitch_y": pitch_y,
        "hit_x": hit_x,
        "hit_y": hit_y,
        "bat_side": _text(play.get("bats"), "abbreviation"),
        "summary_type": _text(play.get("summaryType")),
    }


def _hockey_extra(play: dict[str, Any]) -> dict[str, Any]:
    rink_x, rink_y = _point(play.get("coordinate"), _RINK_X, _RINK_Y)
    return {"rink_x": rink_x, "rink_y": rink_y, "strength": _text(play.get("strength"))}


def _id(value: Any) -> Optional[str]:
    return str(value) if value is not None and value != "" else None


def _int_or_none(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


SPORT_PLAYS: dict[str, SportPlays] = {
    "basketball": SportPlays(
        extra_columns=("shooting_play", "shot_x", "shot_y"),
        key_columns=("game_id", "sequence"),
        clock_required=True,
        raw_plays=_flat_plays,
        extra=_basketball_extra,
    ),
    "football": SportPlays(
        extra_columns=(
            "drive_id", "drive_index", "offense_team_id", "down", "distance", "yard_line",
            "yards_to_endzone", "down_distance_text", "possession_text", "end_yard_line",
            "stat_yardage", "scoring_type", "is_turnover", "is_penalty",
        ),
        key_columns=("game_id", "play_id"),
        clock_required=False,
        raw_plays=_football_plays,
        extra=_football_extra,
        fallback_team_id=lambda play: ((play.get("start") or {}).get("team") or {}).get("id"),
    ),
    "baseball": SportPlays(
        extra_columns=(
            "half_inning", "at_bat_id", "at_bat_pitch_number", "outs", "balls", "strikes",
            "pitch_type", "pitch_velocity", "pitch_x", "pitch_y", "hit_x", "hit_y",
            "bat_side", "summary_type",
        ),
        key_columns=("game_id", "play_id"),
        clock_required=False,
        raw_plays=_flat_plays,
        extra=_baseball_extra,
    ),
    "hockey": SportPlays(
        extra_columns=("rink_x", "rink_y", "strength"),
        key_columns=("game_id", "sequence"),
        clock_required=False,
        raw_plays=_flat_plays,
        extra=_hockey_extra,
    ),
}


__all__ = ["SPORT_PLAYS", "SportPlays", "basketball_shot"]
