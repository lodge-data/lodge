from __future__ import annotations

import httpx
import pytest

from backend.core.connectors.sources.college_sports_data import (
    CollegeBasketballDataSource,
    CollegeFootballDataSource,
    CollegeSportsDataConfigError,
)
from backend.tests.unit.pipelines.college_sports_connector_helpers import (
    FakeAsyncClient,
    drain,
    http_status_error,
    reset_fake_client,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_fake_client() -> None:
    reset_fake_client()


def test_college_basketball_draft_picks_uses_year_and_draft_filters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.requests = []
    FakeAsyncClient.payload = [{"athlete": "Sample Player"}]
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeBasketballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={
            "streams": ["draft_picks"],
            "season": 2026,
            "year": 2025,
            "team": "Duke",
            "conference": "ACC",
            "draft_team": "Chicago Bulls",
            "source_team": "Duke",
            "position": "G",
        },
    )
    drain(source.streams()[0])

    request = FakeAsyncClient.requests[0]
    assert request["url"] == "https://api.collegebasketballdata.com/draft/picks"
    assert request["params"] == {
        "year": 2025,
        "draftTeam": "Chicago Bulls",
        "sourceTeam": "Duke",
        "position": "G",
    }


def test_college_sports_rejects_missing_api_key() -> None:
    with pytest.raises(CollegeSportsDataConfigError, match="credentials.api_key"):
        CollegeFootballDataSource(credentials={}, config={})


def test_college_sports_rejects_unknown_stream() -> None:
    with pytest.raises(CollegeSportsDataConfigError, match="Unsupported stream"):
        CollegeBasketballDataSource(
            credentials={"api_key": "sentinel"},
            config={"streams": ["not_real"]},
        )


def test_college_basketball_rejects_season_before_api_history() -> None:
    with pytest.raises(CollegeSportsDataConfigError, match="config.season must be between 1896"):
        CollegeBasketballDataSource(
            credentials={"api_key": "sentinel"},
            config={"season": 1895},
        )


def test_college_basketball_rejects_unsatisfied_required_partitions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    cases = [
        ("team_roster", {}, "requires config.season"),
        ("team_plays", {}, "requires config.season"),
        ("team_lineups", {}, "requires config.season"),
    ]

    for stream, extra_config, match in cases:
        with pytest.raises(CollegeSportsDataConfigError, match=match):
            source = CollegeBasketballDataSource(
                credentials={"api_key": "sentinel"},
                config={"streams": [stream], "auto_partition": False, **extra_config},
            )
            drain(source.streams()[0])


def test_college_basketball_shooting_stats_auto_partitions_conferences(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.payloads = {
        "https://api.collegebasketballdata.com/conferences": [
            {"abbreviation": "ACC"},
            {"abbreviation": "SEC"},
        ],
        "https://api.collegebasketballdata.com/stats/team/shooting/season": [{"team": "Duke"}],
    }
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeBasketballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={"streams": ["team_shooting_stats"], "season": 2026},
    )
    drain(source.streams()[0])

    assert [(request["url"], request["params"]) for request in FakeAsyncClient.requests] == [
        ("https://api.collegebasketballdata.com/conferences", {}),
        (
            "https://api.collegebasketballdata.com/stats/team/shooting/season",
            {"season": 2026, "conference": "ACC"},
        ),
        (
            "https://api.collegebasketballdata.com/stats/team/shooting/season",
            {"season": 2026, "conference": "SEC"},
        ),
    ]


def test_college_basketball_team_plays_auto_partitions_teams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.payloads = {
        "https://api.collegebasketballdata.com/teams": [
            {"school": "Duke"},
            {"school": "Kansas"},
        ],
        "https://api.collegebasketballdata.com/plays/team": [{"id": 1}],
    }
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeBasketballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={"streams": ["team_plays"], "season": 2026},
    )
    drain(source.streams()[0])

    assert [request["params"] for request in FakeAsyncClient.requests] == [
        {"season": 2026},
        {"season": 2026, "team": "Duke"},
        {"season": 2026, "team": "Kansas"},
    ]


def test_college_basketball_team_roster_allows_season_without_team(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.requests = []
    FakeAsyncClient.payload = [{"athlete": "Sample Player"}]
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeBasketballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={
            "streams": ["team_roster"],
            "season": 2026,
        },
    )
    drain(source.streams()[0])

    request = FakeAsyncClient.requests[0]
    assert request["params"] == {"season": 2026}


def test_college_basketball_required_season_stream_auto_partitions_over_game_seasons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    FakeAsyncClient.payloads = {
        "https://api.collegebasketballdata.com/games": [
            {"season": 2025, "id": 1},
            {"season": "2024", "id": 2},
            {"season": 2025, "id": 3},
        ],
        "https://api.collegebasketballdata.com/teams/roster": [{"athlete": "Sample Player"}],
    }
    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", FakeAsyncClient)

    source = CollegeBasketballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={"streams": ["team_roster"]},
    )
    drain(source.streams()[0])

    assert [(request["url"], request["params"]) for request in FakeAsyncClient.requests] == [
        ("https://api.collegebasketballdata.com/games", {}),
        ("https://api.collegebasketballdata.com/teams/roster", {"season": 2024}),
        ("https://api.collegebasketballdata.com/teams/roster", {"season": 2025}),
    ]


def test_college_basketball_team_specific_stream_requires_team() -> None:
    with pytest.raises(
        CollegeSportsDataConfigError,
        match="requires config.team",
    ):
        source = CollegeBasketballDataSource(
            credentials={"api_key": "sentinel"},
            config={"streams": ["team_plays"], "season": 2026, "auto_partition": False},
        )
        drain(source.streams()[0])


def test_college_sports_classifies_unauthorized_as_auth_revoked() -> None:
    error = CollegeFootballDataSource.categorize_error(http_status_error(401))
    assert error.kind == "auth_revoked"
    assert error.is_terminal is True


def test_college_sports_classifies_rate_limit_retry_after() -> None:
    error = CollegeBasketballDataSource.categorize_error(
        http_status_error(429, headers={"Retry-After": "120"})
    )
    assert error.kind == "rate_limited"
    assert error.retry_after == 120


def test_college_basketball_reports_provider_rate_limit_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.connectors.sources import college_sports_data as sports_mod

    class RateLimitedClient:
        def __init__(self, *args, **kwargs) -> None:
            del args, kwargs
            self.responses = [
                httpx.Response(
                    429,
                    request=httpx.Request(
                        "GET", "https://api.collegebasketballdata.com/games/players"
                    ),
                ),
                httpx.Response(
                    200,
                    json=[{"id": 1, "athlete": "Sample Player"}],
                    request=httpx.Request(
                        "GET", "https://api.collegebasketballdata.com/games/players"
                    ),
                ),
            ]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> None:
            return None

        async def request(self, method: str, url: str, **kwargs):
            del method, url, kwargs
            return self.responses.pop(0)

    monkeypatch.setattr(sports_mod.httpx, "AsyncClient", RateLimitedClient)
    source = CollegeBasketballDataSource(
        credentials={"api_key": "sentinel-token"},
        config={"streams": ["game_player_stats"], "auto_partition": False},
    )
    events: list[dict] = []
    source.set_progress_reporter(events.append)

    drain(source.streams()[0])

    rate_limit = events[0]
    assert rate_limit["phase"] == "provider_rate_limited"
    assert rate_limit["phase_label"] == "Waiting on provider rate limit"
    assert rate_limit["counts"] == {
        "status_message": (
            "CollegeBasketballData.com returned HTTP 429 for /games/players; "
            "retrying request 2 of 4 in 2s"
        ),
        "provider": "CollegeBasketballData.com",
        "provider_status_code": 429,
        "provider_endpoint": "/games/players",
        "provider_retry_attempt": 1,
        "provider_retry_max_attempts": 4,
        "provider_retry_delay_seconds": 2.0,
    }
