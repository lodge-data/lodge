"""ESPN connector beyond college basketball: each sport's plays, box scores, win probability.

Fixtures are small synthetic summaries in ESPN's shape, with the keys the connector reads
(``header``, ``plays``, ``drives``, ``boxscore``, ``rosters``,
``winprobability``, ``gameInfo``). No test touches the network.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from backend.core.connectors.sources.espn.game import EspnGameError, game_row
from backend.core.connectors.sources.espn.leagues import parse_league
from backend.core.connectors.sources.espn.plays import play_columns, play_key_columns, plays_rows
from backend.core.connectors.sources.espn.stats import (
    PLAYER_STAT_COLUMNS,
    WIN_PROBABILITY_COLUMNS,
    player_stat_rows,
    stat_number,
    win_probability_rows,
)

pytestmark = pytest.mark.unit

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "espn"
CFB = parse_league("football/college-football")
NBA = parse_league("basketball/nba")
MLB = parse_league("baseball/mlb")
NHL = parse_league("hockey/nhl")
EPL = parse_league("soccer/eng.1")
NFL = parse_league("football/nfl")
NFL_PRESEASON_EVENT = "400000012"
CFB_EVENT, CFB_OVERTURNED = "400000006", "400000007"
NBA_EVENT, MLB_EVENT, NHL_EVENT, EPL_EVENT = "400000008", "400000009", "400000010", "400000011"


def _summary(league_slug: str, event_id: str) -> dict[str, Any]:
    return json.loads((_FIXTURES / f"summary_{league_slug}_{event_id}.json").read_text())


# -- football ------------------------------------------------------------------


def test_football_plays_come_from_drives_keyed_by_play_id() -> None:
    rows = plays_rows(CFB_EVENT, _summary("college-football", CFB_EVENT), CFB)

    assert len(rows) == 11
    assert all(tuple(row) == play_columns(CFB) for row in rows)
    assert play_key_columns(CFB) == ("game_id", "play_id")
    assert len({row["play_id"] for row in rows}) == 11
    # Timeouts and period ends share the sequence number of the play before them.
    assert len({row["sequence"] for row in rows}) < 11
    assert len({row["drive_id"] for row in rows}) == 3
    assert [row["feed_index"] for row in rows] == list(range(11))
    third_down = next(row for row in rows if row["down"] == 3)
    assert third_down["down_distance_text"] == "3rd & 6 at IRW 29"
    assert (third_down["distance"], third_down["yard_line"], third_down["stat_yardage"]) == (
        6,
        71,
        7,
    )
    # A football play names its offense on start.team, not team.
    assert third_down["team_id"] == third_down["offense_team_id"] == "912"
    assert third_down["team_name"] == "Ironwood Rams"
    # ESPN gives no per-play points in football; the column stays empty, not zero.
    assert {row["score_value"] for row in rows} == {None}
    assert (rows[-1]["home_score"], rows[-1]["away_score"]) == (14, 7)


def test_football_game_row_names_its_sport_and_venue() -> None:
    row = game_row(CFB_EVENT, _summary("college-football", CFB_EVENT), CFB)
    assert row["game_name"] == "Ironwood Rams at Clearwater Stags"
    assert (row["sport"], row["league"]) == ("football", "college-football")
    assert row["venue"] == "Clearwater Field"


def test_feed_whose_running_score_passes_the_final_score_is_refused() -> None:
    # ESPN can keep an overturned touchdown in a play's running score (13)
    # while the final score is 7.
    payload = _summary("college-football", CFB_OVERTURNED)
    with pytest.raises(EspnGameError, match="7-13 \\(home-away\\), past the final score 14-7"):
        plays_rows(CFB_OVERTURNED, payload, CFB)


def test_football_without_drives_has_no_play_by_play() -> None:
    payload = _summary("college-football", CFB_EVENT)
    del payload["drives"]
    with pytest.raises(EspnGameError, match="no drive-by-drive play-by-play"):
        plays_rows(CFB_EVENT, payload, CFB)


# -- basketball, professional -----------------------------------------------------


def test_late_corrections_after_the_final_horn_do_not_fail_a_complete_game() -> None:
    payload = _summary("nba", NBA_EVENT)
    # ESPN has appended stale corrections after "End of Game", with higher
    # sequence numbers and the running score of the moment they describe.
    stray = copy.deepcopy(payload["plays"][10])
    stray.update(id="400000008999", sequenceNumber="99999")
    payload["plays"].append(stray)

    rows = plays_rows(NBA_EVENT, payload, NBA)

    assert len(rows) == 41
    assert rows[-1]["play_id"] == "400000008999"
    assert (rows[-1]["home_score"], rows[-1]["away_score"]) != (17, 16)


def test_nba_box_score_is_one_row_per_player_and_stat() -> None:
    rows = player_stat_rows(NBA_EVENT, _summary("nba", NBA_EVENT), NBA)

    assert all(tuple(row) == PLAYER_STAT_COLUMNS for row in rows)
    assert len({row["athlete_id"] for row in rows}) == 4
    assert {row["stat_group"] for row in rows} == {"game"}
    larkmoor = {row["stat"]: row for row in rows if row["athlete_name"] == "Calix Larkmoor"}
    assert larkmoor["minutes"]["value_number"] == 7.0 and larkmoor["minutes"]["stat_label"] == "MIN"
    assert larkmoor["minutes"]["starter"] is True and larkmoor["minutes"]["position"] == "C"
    shooting = larkmoor["fieldGoalsMade-fieldGoalsAttempted"]
    assert shooting["value_number"] is None and "-" in shooting["value_text"]


def test_win_probability_joins_to_the_plays_by_play_id() -> None:
    payload = _summary("nba", NBA_EVENT)
    points = win_probability_rows(NBA_EVENT, payload, NBA)
    play_ids = {row["play_id"] for row in plays_rows(NBA_EVENT, payload, NBA)}

    assert all(tuple(row) == WIN_PROBABILITY_COLUMNS for row in points)
    assert len(points) == 40 and {row["play_id"] for row in points} <= play_ids
    assert points[0]["home_win_probability"] == pytest.approx(0.607)
    assert all(0 <= row["home_win_probability"] <= 1 for row in points)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"homeWinPercentage": 1.4}, "home win probability of 1.4"),
        ({"homeWinPercentage": None}, "home win probability of None"),
        ({"tiePercentage": True}, "tie probability of True"),
        ({"playId": ""}, "names no play"),
    ],
)
def test_malformed_win_probability_is_an_error(change: dict[str, Any], message: str) -> None:
    payload = _summary("nba", NBA_EVENT)
    payload["winprobability"][3].update(change)
    with pytest.raises(EspnGameError, match=message):
        win_probability_rows(NBA_EVENT, payload, NBA)


def test_repeated_win_probability_play_is_an_error() -> None:
    payload = _summary("nba", NBA_EVENT)
    payload["winprobability"][4]["playId"] = payload["winprobability"][3]["playId"]
    with pytest.raises(EspnGameError, match="repeats play"):
        win_probability_rows(NBA_EVENT, payload, NBA)


def test_box_score_row_with_the_wrong_number_of_values_is_an_error() -> None:
    payload = _summary("nba", NBA_EVENT)
    payload["boxscore"]["players"][0]["statistics"][0]["athletes"][0]["stats"].pop()
    with pytest.raises(EspnGameError, match="values for 14 stats"):
        player_stat_rows(NBA_EVENT, payload, NBA)


def test_preseason_passing_without_qbr_maps_each_value_to_its_own_stat() -> None:
    # ESPN keeps adjQBR in the preseason passing keys but leaves its label and
    # value out, so the remaining seven values line up with the other keys.
    rows = player_stat_rows(NFL_PRESEASON_EVENT, _summary("nfl", NFL_PRESEASON_EVENT), NFL)

    quarterback = {
        row["stat"]: row
        for row in rows
        if row["athlete_name"] == "Tobin Foxglove" and row["stat_group"] == "passing"
    }
    assert [(stat, row["stat_label"], row["value_text"]) for stat, row in quarterback.items()] == [
        ("completions/passingAttempts", "C/ATT", "9/16"),
        ("passingYards", "YDS", "104"),
        ("yardsPerPassAttempt", "AVG", "6.5"),
        ("passingTouchdowns", "TD", "0"),
        ("interceptions", "INT", "0"),
        ("sacks-sackYardsLost", "SACKS", "0-0"),
        ("QBRating", "RTG", "76.0"),
    ]


def test_a_missing_stat_that_is_not_a_known_omission_is_still_an_error() -> None:
    payload = _summary("nfl", NFL_PRESEASON_EVENT)
    passing = payload["boxscore"]["players"][0]["statistics"][0]
    passing["athletes"][0]["stats"].pop()
    with pytest.raises(EspnGameError, match="'passing' box score row has 6 values for 7 stats"):
        player_stat_rows(NFL_PRESEASON_EVENT, payload, NFL)


def test_box_score_for_a_team_not_in_the_game_is_an_error() -> None:
    payload = _summary("nba", NBA_EVENT)
    payload["boxscore"]["players"][0]["team"]["id"] = "999"
    with pytest.raises(EspnGameError, match="unknown team '999'"):
        player_stat_rows(NBA_EVENT, payload, NBA)


def test_game_without_a_box_score_is_an_error_not_an_empty_table() -> None:
    payload = _summary("nba", NBA_EVENT)
    payload["boxscore"] = {"players": []}
    with pytest.raises(EspnGameError, match="no player box score"):
        player_stat_rows(NBA_EVENT, payload, NBA)


# -- baseball --------------------------------------------------------------------


def test_baseball_plays_are_pitch_level_keyed_by_play_id_with_no_clock() -> None:
    rows = plays_rows(MLB_EVENT, _summary("mlb", MLB_EVENT), MLB)

    assert len(rows) == 48
    assert play_key_columns(MLB) == ("game_id", "play_id")
    # Sequence numbers restart at every at-bat.
    assert len({row["sequence"] for row in rows}) < 48
    assert {row["clock_display"] for row in rows} == {None}
    assert {row["half_inning"] for row in rows} == {"top", "bottom", "mid", "end"}
    pitches = [row for row in rows if row["pitch_type"] is not None]
    assert len(pitches) == 24
    assert all(row["at_bat_id"] for row in rows)
    assert (rows[-1]["home_score"], rows[-1]["away_score"]) == (2, 4)


def test_baseball_box_score_has_batting_and_pitching_groups() -> None:
    rows = player_stat_rows(MLB_EVENT, _summary("mlb", MLB_EVENT), MLB)
    assert {row["stat_group"] for row in rows} == {"batting", "pitching"}
    batter = next(row for row in rows if row["athlete_name"] == "Ivo Nettlebrook")
    assert (batter["stat"], batter["value_text"], batter["position"]) == (
        "hits-atBats",
        "2-4",
        "2B",
    )


# -- hockey ----------------------------------------------------------------------


def test_hockey_events_carry_their_rink_location_and_the_clock_counts_up() -> None:
    rows = plays_rows(NHL_EVENT, _summary("nhl", NHL_EVENT), NHL)

    assert len(rows) == 30
    assert "shooting_play" not in rows[0]
    located = [row for row in rows if row["rink_x"] is not None]
    assert len(located) >= 0.9 * len(rows)
    assert all(abs(row["rink_x"]) <= 100 and abs(row["rink_y"]) <= 42.5 for row in located)
    assert (rows[0]["clock_seconds"], rows[-1]["clock_seconds"]) == (0.0, 1200.0)
    assert (rows[-1]["home_score"], rows[-1]["away_score"]) == (3, 1)


def test_league_without_win_probability_says_so() -> None:
    with pytest.raises(EspnGameError, match="no win probability"):
        win_probability_rows(NHL_EVENT, _summary("nhl", NHL_EVENT), NHL)


# -- soccer ----------------------------------------------------------------------


def test_soccer_player_stats_come_from_the_rosters() -> None:
    payload = _summary("eng.1", EPL_EVENT)
    rows = player_stat_rows(EPL_EVENT, payload, EPL)

    assert len({row["athlete_id"] for row in rows}) == 6
    goalkeeper = {row["stat"]: row for row in rows if row["athlete_name"] == "Ivo Nettlebrook"}
    assert goalkeeper["appearances"]["value_number"] == 1.0
    assert goalkeeper["appearances"]["position"] == "G"
    assert goalkeeper["appearances"]["starter"] is True
    game = game_row(EPL_EVENT, payload, EPL)
    assert (game["sport"], game["game_name"], game["venue"]) == (
        "soccer",
        "Rivermouth Town at Quayside Rovers",
        "Quayside Ground",
    )
    # Soccer's season type is ESPN's id for the competition season, not a phase.
    assert (game["season"], game["season_type"]) == (2026, None)


def test_regular_season_games_say_so() -> None:
    row = game_row(CFB_EVENT, _summary("college-football", CFB_EVENT), CFB)
    assert (row["season"], row["season_type"]) == (2026, "regular")


def test_soccer_has_no_play_by_play() -> None:
    with pytest.raises(ValueError, match="no play-by-play for soccer"):
        play_columns(EPL)


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("12", 12.0),
        ("-3", -3.0),
        ("+5", 5.0),
        ("45.2", 45.2),
        (".5", 0.5),
        ("51.3%", 51.3),
        ("5-10", None),
        ("21/38", None),
        ("12:31", None),
        ("--", None),
        ("", None),
        (None, None),
    ],
)
def test_stat_values_are_numbers_only_when_they_are_one(text, number) -> None:
    assert stat_number(text) == number
