"""Matching region features to entities, the pure half of the attachment."""

from __future__ import annotations

import uuid

from backend.modules.ontology.geo.region_geometry import (
    REGION_BOUNDARY_FILES,
    load_region_features,
    match_entities_to_regions,
    normalize_region_name,
)


def _feature(code: str, name: str) -> dict:
    return {
        "type": "Feature",
        "properties": {"id": code, "name": name, "country": code},
        "geometry": {"type": "Point", "coordinates": [0, 0]},
    }


def test_names_fold_accents_case_and_punctuation() -> None:
    assert normalize_region_name("Côte d'Ivoire") == "cote d ivoire"
    assert normalize_region_name("  São Paulo ") == "sao paulo"
    assert normalize_region_name(None) == ""


def test_matching_by_name_uses_aliases_and_codes_and_reports_the_rest() -> None:
    france, zimbabwe, twin_a, twin_b = (uuid.uuid4() for _ in range(4))
    entities = [
        (france, "Republic of France", ["France"], {}),
        (zimbabwe, "ZWE", [], {}),
        (twin_a, "Georgia", [], {}),
        (twin_b, "Georgia", [], {}),
    ]
    features = [
        _feature("FRA", "France"),
        _feature("ZWE", "Zimbabwe"),
        _feature("GEO", "Georgia"),
        _feature("DEU", "Germany"),
    ]
    by_entity, unmatched, ambiguous = match_entities_to_regions(
        entities, features, match_by="name", code_property=None
    )
    assert {k: v["properties"]["id"] for k, v in by_entity.items()} == {
        france: "FRA",
        zimbabwe: "ZWE",
    }
    assert unmatched == ["Germany"]
    assert ambiguous == ["Georgia"]


def test_matching_by_code_reads_a_property() -> None:
    usa = uuid.uuid4()
    entities = [(usa, "United States", [], {"iso3": "usa"})]
    by_entity, unmatched, _ = match_entities_to_regions(
        entities,
        [_feature("USA", "United States of America")],
        match_by="code",
        code_property="iso3",
    )
    assert list(by_entity) == [usa] and unmatched == []


def test_the_bundled_sets_load_with_ids_and_names() -> None:
    for kind in REGION_BOUNDARY_FILES:
        features = load_region_features(kind)
        assert features and all(
            f["properties"].get("id") and f["properties"].get("name") for f in features[:50]
        )
