"""Lossless explicit field selection and rejection of unsafe paths."""

from types import SimpleNamespace

import pytest

from backend.modules.project_branches.rebase_fields import resolved_field_updates


def test_keep_main_endpoint_and_branch_evidence_without_mutating_sources():
    ours = SimpleNamespace(
        to_entity_id="branch-team", properties={"evidence": ["source"], "score": 1}
    )
    main = SimpleNamespace(to_entity_id="main-team", properties={"score": 2, "independent": 3})
    result = resolved_field_updates(
        working=ours,
        main=main,
        columns={"to_entity_id", "properties"},
        updates={},
        choices={
            "/to_entity_id": "main",
            "/properties/score": "main",
            "/properties/independent": "main",
        },
    )
    assert result == {
        "to_entity_id": "main-team",
        "properties": {"evidence": ["source"], "score": 2, "independent": 3},
    }
    result["properties"]["evidence"].append("detached")
    assert ours.properties == {"evidence": ["source"], "score": 1}
    assert main.properties == {"score": 2, "independent": 3}


@pytest.mark.parametrize(
    "choices",
    [
        {"/project_id": "main"},
        {"/id": "branch"},
        {"/unknown": "main"},
        {"/properties/missing": "main"},
        {"/properties/items/0": "main"},
        {"/properties": "main", "/properties/items": "branch"},
        {"/properties/bad~escape": "main"},
        {"/properties": "invented"},
    ],
)
def test_invalid_selection_never_mutates_rows(choices):
    ours = SimpleNamespace(properties={"items": [1]})
    main = SimpleNamespace(properties={"items": [2]})
    with pytest.raises(ValueError):
        resolved_field_updates(
            working=ours, main=main, columns={"properties"}, updates={}, choices=choices
        )
    assert ours.properties == {"items": [1]}
    assert main.properties == {"items": [2]}


def test_explicit_absence_and_escaped_key():
    ours = SimpleNamespace(properties={"remove": 1, "a/b~c": 2})
    main = SimpleNamespace(properties={"a/b~c": 3})
    assert resolved_field_updates(
        working=ours,
        main=main,
        columns={"properties"},
        updates={},
        choices={"/properties/remove": "main", "/properties/a~1b~0c": "main"},
    ) == {"properties": {"a/b~c": 3}}
