"""Virtual app SDK contract for server-projected operational reads."""

from backend.core.agent.app_workspace.sdk_reference import app_sdk_reference


def test_app_sdk_exposes_batched_operational_projection() -> None:
    methods = {item["name"]: item for item in app_sdk_reference()["methods"]}

    assert methods["listOperationalObjects"]["signature"] == (
        "listOperationalObjects({ entityType?, query?, limit?: 1..500, offset?, "
        "includeTypeCounts?, includeRelated?, includeLatestRun? })"
    )
    assert 'view: "summary"' in methods["listEntities"]["note"]
    assert methods["refreshData"]["signature"] == "refreshData()"
    assert "per-row" in methods["listOperationalObjects"]["note"]
