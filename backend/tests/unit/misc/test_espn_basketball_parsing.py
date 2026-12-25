"""ESPN connector, basketball parsing: plays, game rows, teams and shot locations.

Fixtures are small synthetic summaries in ESPN's shape (men's event 400000001,
women's event 400000003, and a scheduled game) with the ``header`` and
``plays`` the connector reads. No test touches the network.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from backend.core.connectors.sources.espn import EspnConfigError, EspnSource
from backend.core.connectors.sources.espn.game import (
    GAME_COLUMNS,
    EspnGameError,
    clock_seconds,
    game_row,
    normalize_event_id,
    team_rows,
)
from backend.core.connectors.sources.espn.leagues import parse_league, scoreboard_url, summary_url
from backend.core.connectors.sources.espn.plays import play_columns, plays_rows
from backend.core.connectors.sources.espn.sport_plays import basketball_shot

pytestmark = pytest.mark.unit

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "espn"
EVENT = "400000001"
WOMENS_EVENT = "400000003"
MEN = parse_league("basketball/mens-college-basketball")
WOMEN = parse_league("basketball/womens-college-basketball")
PLAY_COLUMNS = play_columns(MEN)


def _summary(event_id: str = EVENT) -> dict[str, Any]:
    return json.loads((_FIXTURES / f"summary_{event_id}.json").read_text())


def _womens_summary() -> dict[str, Any]:
    return _summary(WOMENS_EVENT)


def _scheduled() -> dict[str, Any]:
    return json.loads((_FIXTURES / "summary_scheduled.json").read_text())


def test_college_game_flattens_to_one_text_keyed_row_per_play() -> None:
    rows = plays_rows(EVENT, _summary(), MEN)

    assert len(rows) == 40
    assert all(tuple(row) == PLAY_COLUMNS for row in rows)
    first, last = rows[0], rows[-1]
    assert first == {
        "game_id": EVENT,
        "sequence": 101799901,
        "feed_index": 0,
        "play_id": _summary()["plays"][0]["id"],
        "period": 1,
        "clock_display": "20:00",
        "clock_seconds": 1200.0,
        "team_id": "902",
        "team_name": "Lakemont Herons",
        "home_team_id": "902",
        "home_team_name": "Lakemont Herons",
        "away_team_id": "901",
        "away_team_name": "Northfield Otters",
        "type_text": "Jumpball",
        "text": "Jump Ball won by Lakemont",
        "scoring_play": False,
        "score_value": 0,
        "home_score": 0,
        "away_score": 0,
        "shooting_play": False,
        "league": MEN.slug,
        "shot_x": None,
        "shot_y": None,
    }
    assert (last["home_score"], last["away_score"]) == (17, 16)
    assert [row["feed_index"] for row in rows] == list(range(40))
    # Plays with no team (period ends, the final horn) keep an empty id,
    # never a float NaN that would turn the column numeric.
    teamless = [row for row in rows if row["team_id"] is None]
    assert len(teamless) == 5
    assert all(row["team_name"] is None for row in teamless)
    assert {row["team_id"] for row in rows} == {"902", "901", None}
    scoring = [row for row in rows if row["scoring_play"]]
    assert sum(row["score_value"] for row in scoring) == 17 + 16


def test_college_game_becomes_one_game_row_on_its_eastern_date() -> None:
    row = game_row(EVENT, _summary(), MEN)

    assert tuple(row) == GAME_COLUMNS
    # Tipped off 01:50 UTC on Mar 23, which is 9:50 PM Eastern on Mar 22.
    assert row == {
        "espn_event_id": EVENT,
        "game_name": "Northfield Otters at Lakemont Herons",
        "game_date": "2024-03-22",
        "start_time": "2024-03-23T01:50:00+00:00",
        "sport": "basketball",
        "league": MEN.slug,
        "season": 2024,
        "season_type": "postseason",
        "venue": None,
        "home_team_id": "902",
        "home_team": "Lakemont Herons",
        "away_team_id": "901",
        "away_team": "Northfield Otters",
        "home_score": 17,
        "away_score": 16,
        "video_id": None,
    }


def test_womens_game_row_keeps_its_league_and_venue() -> None:
    payload = _womens_summary()
    payload["gameInfo"] = {"venue": {"fullName": "Comet Arena"}}

    row = game_row(WOMENS_EVENT, payload, WOMEN)

    assert row["league"] == WOMEN.slug
    assert row["game_name"] == "Westvale Foxes at Stonehaven Comets"
    assert (row["home_score"], row["away_score"]) == (18, 21)
    assert row["game_date"] == "2025-04-06"
    assert row["venue"] == "Comet Arena"


@pytest.mark.parametrize("value", [None, "", "not a time", "2024-03-23T01:50"])
def test_game_without_a_zoned_start_time_is_an_error(value: Any) -> None:
    payload = _summary()
    payload["header"]["competitions"][0]["date"] = value

    with pytest.raises(EspnGameError, match="start time"):
        game_row(EVENT, payload, MEN)


def test_game_row_refuses_a_game_that_is_not_final() -> None:
    with pytest.raises(EspnGameError, match="not final"):
        game_row("400000004", _scheduled(), MEN)


def test_womens_game_flattens_with_its_league_and_quarters() -> None:
    rows = plays_rows(WOMENS_EVENT, _womens_summary(), WOMEN)

    assert len(rows) == 48
    assert all(tuple(row) == PLAY_COLUMNS for row in rows)
    assert {row["league"] for row in rows} == {WOMEN.slug}
    assert {row["period"] for row in rows} == {1, 2, 3, 4}
    assert rows[0]["clock_seconds"] == 600.0
    assert (rows[0]["home_team_name"], rows[0]["away_team_name"]) == (
        "Stonehaven Comets",
        "Westvale Foxes",
    )
    assert (rows[-1]["home_score"], rows[-1]["away_score"]) == (18, 21)


@pytest.mark.parametrize(
    ("payload", "league", "slug"),
    [
        (_summary, WOMEN, MEN.slug),
        (_womens_summary, MEN, WOMEN.slug),
    ],
)
def test_summary_from_another_league_is_refused(payload, league, slug: str) -> None:
    match = f"league '{slug}', not the requested '{league.slug}'"
    with pytest.raises(EspnGameError, match=match):
        plays_rows(EVENT, payload(), league)


def test_summary_without_a_league_is_refused() -> None:
    payload = _summary()
    del payload["header"]["league"]
    with pytest.raises(EspnGameError, match="league None"):
        plays_rows(EVENT, payload, MEN)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("400000001", "400000001"),
        (" 400000001 ", "400000001"),
        (400000001, "400000001"),
        (400000001.0, "400000001"),
        (None, None),
        ("", None),
        (float("nan"), None),
    ],
)
def test_event_ids_normalize_to_text(value: Any, expected: str | None) -> None:
    assert normalize_event_id(value) == expected


@pytest.mark.parametrize("value", ["4016&event=1", "../summary", "1.5", 1.5, True, "-1", "x" * 3])
def test_malformed_event_ids_are_refused_before_any_url(value: Any) -> None:
    with pytest.raises(ValueError):
        normalize_event_id(value)


def test_summary_url_is_fixed_host_and_path() -> None:
    assert summary_url(EVENT, MEN) == (
        "https://site.api.espn.com/apis/site/v2/sports/basketball/"
        f"mens-college-basketball/summary?event={EVENT}"
    )
    assert summary_url(WOMENS_EVENT, WOMEN) == (
        "https://site.api.espn.com/apis/site/v2/sports/basketball/"
        f"womens-college-basketball/summary?event={WOMENS_EVENT}"
    )
    assert scoreboard_url(WOMEN) == (
        "https://site.api.espn.com/apis/site/v2/sports/basketball/"
        "womens-college-basketball/scoreboard"
    )
    assert scoreboard_url(parse_league("football/college-football"), date(2026, 10, 31), "80") == (
        "https://site.api.espn.com/apis/site/v2/sports/football/college-football/"
        "scoreboard?dates=20261031&limit=1000&groups=80"
    )


@pytest.mark.parametrize(
    ("display", "seconds"),
    [("20:00", 1200.0), ("12:34", 754.0), ("0:45.2", 45.2), ("45.2", 45.2), ("0:00", 0.0)],
)
def test_clock_display_parses_to_seconds_left(display: str, seconds: float) -> None:
    assert clock_seconds(display) == pytest.approx(seconds)


def test_unrecognized_clock_is_an_error_naming_the_play() -> None:
    payload = _summary()
    payload["plays"][5]["clock"]["displayValue"] = "Halftime"
    with pytest.raises(EspnGameError, match="unrecognized game clock 'Halftime'"):
        plays_rows(EVENT, payload, MEN)


def test_scheduled_game_is_not_final() -> None:
    with pytest.raises(EspnGameError, match=r"not final \(11/10 - TBD\)"):
        plays_rows("400000004", _scheduled(), MEN)


def test_in_progress_game_is_not_final() -> None:
    payload = _summary()
    status = payload["header"]["competitions"][0]["status"]["type"]
    status.update({"completed": False, "state": "in", "detail": "8:12 - 2nd Half"})
    with pytest.raises(EspnGameError, match=r"not final \(8:12 - 2nd Half\)"):
        plays_rows(EVENT, payload, MEN)


def test_final_game_without_plays_is_an_error_not_an_empty_table() -> None:
    payload = _summary()
    payload["plays"] = []
    with pytest.raises(EspnGameError, match="no play-by-play"):
        plays_rows(EVENT, payload, MEN)
    del payload["plays"]
    with pytest.raises(EspnGameError, match="no play-by-play"):
        plays_rows(EVENT, payload, MEN)


def test_feed_that_stops_short_of_the_final_score_is_incomplete() -> None:
    payload = _summary()
    payload["plays"] = payload["plays"][:20]
    with pytest.raises(EspnGameError, match="incomplete: no play reaches the final score.* 17-16"):
        plays_rows(EVENT, payload, MEN)


def test_play_for_a_team_not_in_the_game_is_an_error() -> None:
    payload = _summary()
    payload["plays"][3]["team"] = {"id": "999"}
    with pytest.raises(EspnGameError, match="unknown team 999"):
        plays_rows(EVENT, payload, MEN)


def test_repeated_sequence_number_is_an_error() -> None:
    payload = _summary()
    payload["plays"][4]["sequenceNumber"] = payload["plays"][3]["sequenceNumber"]
    with pytest.raises(EspnGameError, match="repeats a sequence"):
        plays_rows(EVENT, payload, MEN)


def test_field_goal_attempts_keep_their_shot_location_and_nothing_else_does() -> None:
    rows = plays_rows(EVENT, _summary(), MEN)

    attempts = [
        row for row in rows if row["shooting_play"] and "FreeThrow" not in (row["type_text"] or "")
    ]
    others = [row for row in rows if row not in attempts]
    located = [row for row in attempts if row["shot_x"] is not None]
    # ESPN leaves a few attempts unlocated (a sentinel); those stay null rather than guessed.
    assert len(located) >= 0.9 * len(attempts)
    assert all((row["shot_x"] is None) == (row["shot_y"] is None) for row in attempts)
    assert all(0 <= row["shot_x"] <= 50 and 0 <= row["shot_y"] <= 47 for row in located)
    assert all(row["shot_x"] is None and row["shot_y"] is None for row in others)
    layups = [row for row in located if "Layup" in (row["text"] or "")]
    assert layups and all(abs(row["shot_x"] - 25) <= 6 and row["shot_y"] <= 8 for row in layups)


def test_shot_location_refuses_sentinels_and_placeholders() -> None:
    def play(**over):
        return {
            "shootingPlay": True,
            "type": {"text": "JumpShot"},
            "coordinate": {"x": 10, "y": 20},
            **over,
        }

    assert basketball_shot(play()) == (10.0, 20.0)
    assert basketball_shot(play(coordinate={"x": -214748340, "y": -214748365})) == (None, None)
    assert basketball_shot(play(type={"text": "MadeFreeThrow"}, coordinate={"x": 25, "y": 0})) == (
        None,
        None,
    )
    assert basketball_shot(play(shootingPlay=False)) == (None, None)
    assert basketball_shot(play(coordinate=None)) == (None, None)
    assert basketball_shot(play(coordinate={"x": True, "y": 3})) == (None, None)


def test_team_rows_preserve_ids_metadata_and_league() -> None:
    rows = team_rows(EVENT, _summary(), MEN)
    assert {(r["espn_team_id"], r["name"], r["league"]) for r in rows} == {
        ("902", "Lakemont Herons", MEN.slug),
        ("901", "Northfield Otters", MEN.slug),
    }
    lakemont = next(r for r in rows if r["espn_team_id"] == "902")
    assert lakemont["abbreviation"] == "LKH" and lakemont["color"] == "a00000"


def test_team_rows_reject_missing_names_and_duplicate_ids() -> None:
    summary = _summary()
    home, away = summary["header"]["competitions"][0]["competitors"]
    home["team"]["displayName"] = ""
    with pytest.raises(EspnGameError, match="no id or display name"):
        team_rows(EVENT, summary, MEN)
    home["team"]["displayName"] = "Lakemont"
    away["id"] = home["id"]
    with pytest.raises(EspnGameError, match="same team on both sides"):
        team_rows(EVENT, summary, MEN)


def test_team_rows_reject_non_text_optional_metadata() -> None:
    summary = _summary()
    summary["header"]["competitions"][0]["competitors"][0]["team"]["color"] = 123
    with pytest.raises(EspnGameError, match="invalid abbreviation or color"):
        team_rows(EVENT, summary, MEN)


def test_team_output_is_opt_in_and_rejects_colliding_names() -> None:
    config: dict[str, Any] = {"seed_mode": "list", "seed_items": [EVENT]}
    assert EspnSource.predict_table_names(config) == ["espn_plays", "espn_games"]
    config["teams_table_name"] = "teams"
    assert EspnSource.predict_table_names(config) == ["espn_plays", "espn_games", "teams"]
    config["teams_table_name"] = "espn_plays"
    with pytest.raises(EspnConfigError, match="must be distinct"):
        EspnSource({}, config)
