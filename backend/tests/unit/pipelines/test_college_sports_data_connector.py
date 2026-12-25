import pytest

from backend.core.connectors.sources.college_sports_data import (
    CollegeBasketballDataSource,
    CollegeFootballDataSource,
    CollegeSportsDataConfigError,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.tests.unit.pipelines.college_sports_connector_helpers import (
    FakeAsyncClient,
    drain,
    reset_fake_client,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_fake_client() -> None:
    reset_fake_client()


def test_college_sports_sources_register_with_registry() -> None:
    assert SourceRegistry.get("college_football_data") is CollegeFootballDataSource
    assert SourceRegistry.get("college_basketball_data") is CollegeBasketballDataSource


def test_college_football_predicts_default_table_names() -> None:
    assert CollegeFootballDataSource.predict_table_names({}) == [
        "cfbd_teams",
        "cfbd_conferences",
        "cfbd_venues",
    ]


def test_college_basketball_predicts_selected_table_names() -> None:
    assert (
        CollegeBasketballDataSource.predict_table_names({"streams": ["ratings/srs", "games"]})
        is None
    )
    assert CollegeBasketballDataSource.predict_table_names(
        {"streams": ["srs_ratings", "games"]}
    ) == ["cbbd_srs_ratings", "cbbd_games"]


def test_college_sports_specs_require_secret_api_key() -> None:
    for source_cls in (CollegeFootballDataSource, CollegeBasketballDataSource):
        spec = source_cls.spec()
        api_key = spec.credentials_schema["properties"]["api_key"]
        assert api_key["x-lodge-secret"] is True
        assert spec.credentials_schema["required"] == ["api_key"]
        assert spec.features["supports_check_connection"] is True
        assert spec.features["supports_incremental"] is False
        assert spec.config_schema["properties"]["partitions"]["type"] == "object"
        assert spec.config_schema["properties"]["max_requests_per_stream"]["default"] == 500
        slicing = spec.features["request_slicing"]
        assert slicing["enabled"] is True
        assert slicing["stream_field"] == "streams"
        assert slicing["partition_field"] == "partitions"
        assert slicing["auto_partition_field"] == "auto_partition"
        assert slicing["max_requests_field"] == "max_requests_per_stream"
        assert slicing["max_records_field"] == "max_records_per_stream"
        assert slicing["streams"]
        assert slicing["partition_fields"]
        stream_map = {stream["key"]: stream for stream in slicing["streams"]}
        if source_cls is CollegeFootballDataSource:
            for key in (
                "games",
                "game_team_stats",
                "game_player_stats",
                "team_season_stats",
                "player_season_stats",
                "advanced_season_stats",
                "rankings",
                "srs_ratings",
                "fpi_ratings",
                "sp_ratings",
                "records",
                "calendar",
                "lines",
                "game_media",
                "game_weather",
                "talent",
                "recruiting_players",
                "returning_production",
                "ppa_teams",
                "ppa_games",
                "ppa_players_season",
                "ppa_players_games",
                "plays",
            ):
                assert stream_map[key]["auto_discover"] == ["year"]
        if source_cls is CollegeBasketballDataSource:
            for key in (
                "team_season_stats",
                "team_shooting_stats",
                "player_season_stats",
                "player_shooting_stats",
                "team_roster",
                "team_plays",
                "team_lineups",
            ):
                assert stream_map[key]["auto_discover"] == ["season"]


def test_college_football_stream_uses_openapi_query_names_and_flattens_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.requests = []
    FakeAsyncClient.payload = [
        {
            "id": 401,
            "startDate": "2025-09-01T16:00:00Z",
            "homeTeam": "Texas",
            "awayTeam": "Rice",
            "weather": {"temperature": 96, "windSpeed": 8},
            "homeLineScores": [7, 14, 7, 7],
        },
        {"id": 402, "homeTeam": "Ohio State"},
    ]
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "Bearer sentinel-token"},
        config={
            "streams": ["games"],
            "year": 2025,
            "week": 1,
            "team": "Texas",
            "max_records_per_stream": 1,
        },
    )
    rows = drain(source.streams()[0])

    request = FakeAsyncClient.requests[0]
    assert request["url"] == "https://api.collegefootballdata.com/games"
    assert request["headers"]["Authorization"] == "Bearer sentinel-token"
    assert request["params"] == {
        "year": 2025,
        "week": 1,
        "team": "Texas",
    }
    assert len(rows) == 1
    assert rows[0]["_lodge_stream"] == "cfbd_games"
    assert rows[0]["start_date"] == "2025-09-01T16:00:00Z"
    assert rows[0]["home_team"] == "Texas"
    assert rows[0]["weather_temperature"] == 96
    assert rows[0]["weather_wind_speed"] == 8
    assert rows[0]["home_line_scores"] == "[7,14,7,7]"
    assert source._accumulator["cfbd_games"] == rows


def test_college_basketball_stream_uses_season_and_date_range_params(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.requests = []
    FakeAsyncClient.payload = [{"id": 1, "homeTeam": "Duke", "status": "final"}]
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeBasketballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={
            "streams": ["games"],
            "season": 2026,
            "team": "Duke",
            "status": "final",
            "start_date_range": "2026-01-01T00:00:00Z",
            "end_date_range": "2026-02-01T00:00:00Z",
        },
    )
    rows = drain(source.streams()[0])

    request = FakeAsyncClient.requests[0]
    assert request["url"] == "https://api.collegebasketballdata.com/games"
    assert request["headers"]["Authorization"] == "Bearer sentinel-token"
    assert request["params"] == {
        "season": 2026,
        "team": "Duke",
        "startDateRange": "2026-01-01T00:00:00Z",
        "endDateRange": "2026-02-01T00:00:00Z",
        "status": "final",
    }
    assert rows[0]["home_team"] == "Duke"


def test_college_football_ppa_player_games_uses_documented_filters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.requests = []
    FakeAsyncClient.payload = [{"playerId": "abc", "team": "Texas"}]
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={
            "streams": ["ppa_players_games"],
            "year": 2025,
            "week": 4,
            "season_type": "regular",
            "team": "Texas",
            "conference": "SEC",
            "position": "QB",
            "player_id": "abc",
            "threshold": 12.5,
            "exclude_garbage_time": True,
        },
    )
    drain(source.streams()[0])

    request = FakeAsyncClient.requests[0]
    assert request["url"] == "https://api.collegefootballdata.com/ppa/players/games"
    assert request["params"] == {
        "year": 2025,
        "week": 4,
        "seasonType": "regular",
        "team": "Texas",
        "position": "QB",
        "playerId": "abc",
        "threshold": 12.5,
        "excludeGarbageTime": True,
    }


def test_college_football_recruiting_players_does_not_reuse_division_classification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.requests = []
    FakeAsyncClient.payload = [{"name": "Sample Recruit"}]
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={
            "streams": ["recruiting_players"],
            "year": 2026,
            "classification": "fbs",
        },
    )
    drain(source.streams()[0])

    request = FakeAsyncClient.requests[0]
    assert request["url"] == "https://api.collegefootballdata.com/recruiting/players"
    assert request["params"] == {
        "year": 2026,
    }


def test_college_football_recruiting_players_emits_recruit_classification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.requests = []
    FakeAsyncClient.payload = [{"name": "Sample Recruit"}]
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={
            "streams": ["recruiting_players"],
            "year": 2026,
            "recruit_classification": "HighSchool",
        },
    )
    drain(source.streams()[0])

    request = FakeAsyncClient.requests[0]
    assert request["params"] == {
        "year": 2026,
        "classification": "HighSchool",
    }


def test_college_football_recruiting_players_auto_partitions_over_discovered_years(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.payloads = {
        "https://api.collegefootballdata.com/recruiting/teams": [
            {"year": 2026, "team": "Texas"},
            {"year": 2024, "team": "Ohio State"},
            {"year": 2026, "team": "Georgia"},
        ],
        "https://api.collegefootballdata.com/recruiting/players": [{"name": "Sample Recruit"}],
    }
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={"streams": ["recruiting_players"]},
    )
    drain(source.streams()[0])

    assert [(request["url"], request["params"]) for request in FakeAsyncClient.requests] == [
        ("https://api.collegefootballdata.com/recruiting/teams", {}),
        ("https://api.collegefootballdata.com/recruiting/players", {"year": 2024}),
        ("https://api.collegefootballdata.com/recruiting/players", {"year": 2026}),
    ]


def test_college_football_recruiting_players_falls_back_to_team_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.payloads = {
        "https://api.collegefootballdata.com/recruiting/teams": [],
        "https://api.collegefootballdata.com/teams": [
            {"school": "Texas"},
            {"school": "Ohio State"},
        ],
        "https://api.collegefootballdata.com/recruiting/players": [{"name": "Sample Recruit"}],
    }
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={"streams": ["recruiting_players"]},
    )
    drain(source.streams()[0])

    assert [(request["url"], request["params"]) for request in FakeAsyncClient.requests] == [
        ("https://api.collegefootballdata.com/recruiting/teams", {}),
        ("https://api.collegefootballdata.com/teams", {}),
        ("https://api.collegefootballdata.com/recruiting/players", {"team": "Texas"}),
        ("https://api.collegefootballdata.com/recruiting/players", {"team": "Ohio State"}),
    ]


def test_college_football_recruiting_players_allows_team_without_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.requests = []
    FakeAsyncClient.payload = [{"name": "Sample Recruit"}]
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={
            "streams": ["recruiting_players"],
            "team": "Texas",
        },
    )
    drain(source.streams()[0])

    request = FakeAsyncClient.requests[0]
    assert request["params"] == {"team": "Texas"}


def test_college_football_required_year_stream_auto_partitions_over_elo_years(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.payloads = {
        "https://api.collegefootballdata.com/ratings/elo": [
            {"year": 2025, "team": "Texas"},
            {"year": "2024", "team": "Ohio State"},
            {"year": 2025, "team": "Georgia"},
        ],
        "https://api.collegefootballdata.com/stats/player/season": [{"player": "Sample Player"}],
    }
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={"streams": ["player_season_stats"]},
    )
    drain(source.streams()[0])

    assert [(request["url"], request["params"]) for request in FakeAsyncClient.requests] == [
        ("https://api.collegefootballdata.com/ratings/elo", {}),
        ("https://api.collegefootballdata.com/stats/player/season", {"year": 2024}),
        ("https://api.collegefootballdata.com/stats/player/season", {"year": 2025}),
    ]


def test_college_football_rejects_unsatisfied_required_partitions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    cases = [
        ("games", {}, "requires one of config.year or config.game_id"),
        ("lines", {}, "requires one of config.year or config.game_id"),
        ("calendar", {}, "requires config.year"),
        ("rankings", {}, "requires config.year"),
        ("ppa_players_games", {}, "requires config.year"),
    ]

    for stream, extra_config, match in cases:
        with pytest.raises(CollegeSportsDataConfigError, match=match):
            source = CollegeFootballDataSource(
                credentials={"api_key": "sentinel-token"},
                config={"streams": [stream], "auto_partition": False, **extra_config},
            )
            drain(source.streams()[0])


def test_college_football_game_team_stats_auto_partitions_weeks_from_calendar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.payloads = {
        "https://api.collegefootballdata.com/calendar": [{"week": 1}, {"week": 2}],
        "https://api.collegefootballdata.com/games/teams": [{"gameId": 1}],
    }
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={"streams": ["game_team_stats"], "year": 2025},
    )
    drain(source.streams()[0])

    assert [request["params"] for request in FakeAsyncClient.requests] == [
        {"year": 2025},
        {"year": 2025, "week": 1},
        {"year": 2025, "week": 2},
    ]


def test_college_football_games_iterates_configured_year_partitions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.payload = [{"id": 1}]
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={
            "streams": ["games"],
            "partitions": {"years": ["2024", "2025"]},
        },
    )
    drain(source.streams()[0])

    assert [request["params"] for request in FakeAsyncClient.requests] == [
        {"year": 2024},
        {"year": 2025},
    ]


def test_college_football_ppa_players_season_allows_player_without_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.requests = []
    FakeAsyncClient.payload = [{"playerId": "abc"}]
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeFootballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={
            "streams": ["ppa_players_season"],
            "player_id": "abc",
        },
    )
    drain(source.streams()[0])

    request = FakeAsyncClient.requests[0]
    assert request["params"] == {"playerId": "abc"}
