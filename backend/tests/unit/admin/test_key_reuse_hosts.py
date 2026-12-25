"""A reused key may reach any path on its saved host, and no other host."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.core.connectors.security.accounts import require_within_selection
from backend.core.connectors.security.key_reuse import (
    key_origin,
    key_url_fields,
    require_same_hosts,
)

SAVED = {"dataset_url": "https://rest.courtmetrics.com/v1/games?season=2025"}


def test_url_addressed_key_connectors_name_their_url_fields() -> None:
    assert key_url_fields("http_dataset") == ("dataset_url",)
    assert key_url_fields("firecrawl") == ("api_base_url",)


def test_sign_in_and_non_url_connectors_have_no_key_url_fields() -> None:
    assert key_url_fields("jira") == ()
    assert key_url_fields("courtlistener_recap") == ()
    assert key_url_fields("not_a_connector") == ()


def test_host_case_and_the_default_port_do_not_change_the_origin() -> None:
    assert key_origin("https://Rest.CourtMetrics.com:443/a") == key_origin(
        "https://rest.courtmetrics.com/b?x=1"
    )
    assert key_origin("http://Example.org:80/") == key_origin("http://example.org")


def test_a_non_default_port_or_another_scheme_is_another_origin() -> None:
    assert key_origin("https://rest.courtmetrics.com:8443/") != key_origin(
        "https://rest.courtmetrics.com/"
    )
    assert key_origin("http://rest.courtmetrics.com/") != key_origin(
        "https://rest.courtmetrics.com/"
    )


def test_same_host_with_another_path_and_query_is_allowed() -> None:
    require_same_hosts(
        "http_dataset",
        SAVED,
        {"dataset_url": "https://REST.courtmetrics.com:443/v1/players?team=12"},
    )


@pytest.mark.parametrize(
    ("wanted", "label"),
    [
        ("https://attacker.example/collect", "rest.courtmetrics.com"),
        ("https://rest.courtmetrics.com.attacker.example/v1", "rest.courtmetrics.com"),
        ("https://rest.courtmetrics.com:8443/v1", "rest.courtmetrics.com"),
        ("http://rest.courtmetrics.com/v1", "rest.courtmetrics.com"),
        ("not a url", "rest.courtmetrics.com"),
    ],
)
def test_another_host_is_refused_with_the_saved_host(wanted: str, label: str) -> None:
    with pytest.raises(HTTPException) as refused:
        require_same_hosts("http_dataset", SAVED, {"dataset_url": wanted})

    assert refused.value.status_code == 403
    assert refused.value.detail == f"This key can only be used with {label}."


def test_a_saved_plain_http_host_is_named_with_its_scheme() -> None:
    with pytest.raises(HTTPException) as refused:
        require_same_hosts(
            "http_dataset",
            {"dataset_url": "http://data.example.org:8080/a"},
            {"dataset_url": "http://data.example.org/a"},
        )

    assert refused.value.detail == "This key can only be used with http://data.example.org:8080."


def test_an_unset_url_falls_back_to_the_connector_default() -> None:
    require_same_hosts("firecrawl", {}, {"api_base_url": ""})
    with pytest.raises(HTTPException):
        require_same_hosts("firecrawl", {}, {"api_base_url": "https://firecrawl.attacker.example"})


def test_non_url_connectors_are_not_limited_by_host() -> None:
    require_same_hosts("courtlistener_recap", {"resource": "dockets"}, {"resource": "parties"})


def test_a_non_ascii_host_is_refused() -> None:
    # IDNA versions map some letters differently, so the checked host could
    # differ from the host a connector reaches.
    with pytest.raises(HTTPException) as refused:
        require_same_hosts(
            "http_dataset",
            {"dataset_url": "https://api.massdata.com/v1"},
            {"dataset_url": "https://api.maßdata.com/v1"},
        )

    assert refused.value.status_code == 403


DATASET = {
    "dataset_url": "https://rest.courtmetrics.com/v1/games",
    "data_format": "json",
    "primary_key": ["id"],
    "auth_type": "api_key_header",
    "auth_header_name": "X-Api-Key",
}


def test_another_endpoint_on_the_host_may_read_its_own_shape() -> None:
    require_within_selection(
        "http_dataset",
        DATASET,
        {
            **DATASET,
            "dataset_url": "https://rest.courtmetrics.com/v1/players.csv",
            "data_format": "csv",
            "primary_key": ["player_id"],
        },
    )


@pytest.mark.parametrize(
    "change",
    [
        {"auth_type": "api_key_query", "auth_query_param": "key"},
        {"auth_header_name": "X-Forwarded-Key"},
    ],
)
def test_the_way_the_key_is_attached_must_match(change: dict) -> None:
    with pytest.raises(HTTPException) as refused:
        require_within_selection("http_dataset", DATASET, {**DATASET, **change})

    assert refused.value.status_code == 403


def test_a_url_whose_path_picks_the_resource_must_match_whole() -> None:
    saved = {"baq_url": "https://erp.example.com/api/v2/odata/Co/BaqSvc/SalesSummary"}
    wanted = {"baq_url": "https://erp.example.com/api/v2/odata/Co/BaqSvc/PayrollDetail"}

    with pytest.raises(HTTPException):
        require_within_selection("epicor", saved, wanted)


def test_other_selectors_of_a_url_connector_must_still_match() -> None:
    saved = {"base_url": "https://sysml.example.com/api", "project_id": "alpha"}

    require_within_selection(
        "sysml_v2", saved, {**saved, "base_url": "https://sysml.example.com/v2"}
    )
    with pytest.raises(HTTPException):
        require_within_selection("sysml_v2", saved, {**saved, "project_id": "beta"})
