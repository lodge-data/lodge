"""SysML v2 normalization: elements, relationships, provenance, malformed input."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from backend.core.connectors.sources.sysml_v2.file_input import parse_export
from backend.core.connectors.sources.sysml_v2.normalize import (
    SourceLocator,
    normalize_items,
    relationship_kind,
)

pytestmark = pytest.mark.unit

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "sysml_v2" / "vehicle_model.json"
LOCATOR = SourceLocator(
    source_kind="api",
    locator="https://sysml.example.org/api/projects/P1/commits/C1",
    project_id="P1",
    commit_id="C1",
)


def _items() -> list[Any]:
    return json.loads(FIXTURE.read_text())


def _by_name(model, name: str) -> dict[str, Any]:
    matches = [row for row in model.elements if row["name"] == name]
    assert len(matches) == 1, name
    return matches[0]


def _edges(model, kind: str) -> list[dict[str, Any]]:
    return [edge for edge in model.relationships if edge["relationship_kind"] == kind]


def test_every_fixture_element_becomes_one_row_typed_by_its_at_type() -> None:
    items = _items()
    model = normalize_items(items, LOCATOR)
    assert len(model.elements) == len(items) == 27
    assert model.issues == []
    assert [row["element_id"] for row in model.elements] == [item["@id"] for item in items]
    assert {row["element_type"] for row in model.elements} >= {
        "Package",
        "PartDefinition",
        "PartUsage",
        "AttributeUsage",
        "PortUsage",
        "PortDefinition",
        "RequirementDefinition",
        "RequirementUsage",
        "SatisfyRequirementUsage",
        "VerificationCaseUsage",
        "ConnectionUsage",
        "FeatureTyping",
        "Subclassification",
        "OwningMembership",
        "Documentation",
    }
    assert model.report["element_types"]["PartUsage"] == 4


def test_rows_carry_name_qualified_name_owner_and_provenance() -> None:
    model = normalize_items(_items(), LOCATOR)
    pkg, vehicle, mass = (_by_name(model, n) for n in ("VehicleModel", "Vehicle", "mass"))
    assert pkg["qualified_name"] == "VehicleModel"
    assert pkg["owner_id"] is None
    assert vehicle["qualified_name"] == "VehicleModel::Vehicle"
    assert vehicle["owner_id"] == pkg["element_id"]
    assert mass["qualified_name"] == "VehicleModel::Vehicle::mass"
    assert mass["owner_id"] == vehicle["element_id"]
    for row in model.elements:
        assert row["source_locator"] == LOCATOR.locator
        assert row["source_kind"] == "api"
        assert row["project_id"] == "P1"
        assert row["commit_id"] == "C1"
        assert row["row_key"] == f"C1:{row['element_id']}"
        assert json.loads(row["properties_json"])["@id"] == row["element_id"]


def test_documentation_text_lands_on_the_documented_element() -> None:
    model = normalize_items(_items(), LOCATOR)
    assert _by_name(model, "Vehicle")["description"] == "A passenger vehicle."
    assert (
        _by_name(model, "MassRequirement")["description"]
        == "The vehicle mass shall not exceed 2000 kg."
    )
    assert _by_name(model, "VehicleModel")["description"].startswith("Example vehicle model")
    assert _by_name(model, "mass")["description"] is None


def test_traceability_edges_for_satisfy_verify_typing_and_connections() -> None:
    model = normalize_items(_items(), LOCATOR)
    ids = {row["name"]: row["element_id"] for row in model.elements if row["name"]}

    satisfy = _edges(model, "satisfy")
    assert [(e["source_id"], e["target_id"], e["relationship_type"]) for e in satisfy] == [
        (ids["vehicle1"], ids["massLimit"], "SatisfyRequirementUsage")
    ]
    verify = _edges(model, "verify")
    assert [(e["source_id"], e["target_id"]) for e in verify] == [
        (ids["massTest"], ids["massLimit"])
    ]
    typing = {(e["source_id"], e["target_id"]) for e in _edges(model, "typing")}
    assert typing == {
        (ids["engine"], ids["Engine"]),
        (ids["vehicle1"], ids["Vehicle"]),
        (ids["massLimit"], ids["MassRequirement"]),
    }
    connection = _edges(model, "connection")
    assert [(e["source_id"], e["target_id"]) for e in connection] == [
        (ids["fuelPort"], ids["tankPort"])
    ]
    specialization = _edges(model, "specialization")
    assert [(e["source_id"], e["target_id"]) for e in specialization] == [
        (ids["Engine"], ids["Powertrain"])
    ]
    assert len(_edges(model, "membership")) == 2


def test_ownership_edges_exist_for_owned_non_relationship_elements_only() -> None:
    model = normalize_items(_items(), LOCATOR)
    ownership = _edges(model, "ownership")
    owned_ids = {e["target_id"] for e in ownership}
    relationship_ids = {row["element_id"] for row in model.elements if row["is_relationship"]}
    assert not owned_ids & relationship_ids
    vehicle = _by_name(model, "Vehicle")
    mass = _by_name(model, "mass")
    assert (vehicle["element_id"], mass["element_id"]) in {
        (e["source_id"], e["target_id"]) for e in ownership
    }
    assert all(e["origin"] == "ownership" for e in ownership)
    # Relationship elements appear once per pair, keyed by commit + element + ends.
    keys = [e["row_key"] for e in model.relationships]
    assert len(keys) == len(set(keys))
    assert model.report["dangling_references"] == 0


def test_relationship_flag_marks_relationship_elements() -> None:
    model = normalize_items(_items(), LOCATOR)
    flagged = {row["element_type"] for row in model.elements if row["is_relationship"]}
    assert flagged == {
        "FeatureTyping",
        "Subclassification",
        "RequirementVerificationMembership",
        "OwningMembership",
        "ConnectionUsage",
        "SatisfyRequirementUsage",
    }


def test_unknown_types_are_kept_typed_by_their_at_type() -> None:
    items = [
        {"@id": "a", "@type": "FutureSysmlThing", "declaredName": "Novel", "extra": {"x": 1}},
    ]
    model = normalize_items(items, LOCATOR)
    assert model.issues == []
    row = model.elements[0]
    assert row["element_type"] == "FutureSysmlThing"
    assert row["name"] == "Novel"
    assert json.loads(row["properties_json"])["extra"] == {"x": 1}


def test_malformed_items_are_reported_not_dropped() -> None:
    items: list[Any] = [
        {"@id": "ok", "@type": "Package", "declaredName": "Good"},
        "not an object",
        42,
        {"@type": "PartUsage", "declaredName": "No id"},
        {"@id": "ok", "@type": "Package", "declaredName": "Again"},
        {"@id": "typeless", "declaredName": "Typeless"},
    ]
    model = normalize_items(items, LOCATOR)
    assert [row["element_id"] for row in model.elements] == ["ok", "typeless"]
    by_index = {issue["item_index"]: issue for issue in model.issues}
    assert set(by_index) == {1, 2, 3, 4, 5}
    assert by_index[1]["severity"] == "error" and "str" in by_index[1]["reason"]
    assert "int" in by_index[2]["reason"]
    assert by_index[3]["reason"] == "element has no @id"
    assert "repeated element id" in by_index[4]["reason"]
    assert by_index[4]["element_id"] == "ok"
    assert by_index[5]["severity"] == "warning"
    assert json.loads(by_index[1]["raw_json"]) == "not an object"
    assert len({issue["row_key"] for issue in model.issues}) == len(model.issues)
    assert model.report["items_received"] == 6
    assert model.report["issues_error"] == 4
    assert model.report["issues_warning"] == 1
    assert model.report["elements"] == 2


def test_legacy_identity_payload_wrapper_is_unwrapped() -> None:
    items = [
        {
            "identity": {"@id": "id-1"},
            "payload": {"@type": "PartUsage", "declaredName": "wrapped"},
        },
        {"payload": {"@id": "id-2", "@type": "PartUsage"}, "identity": {"@id": "id-2"}},
    ]
    model = normalize_items(items, LOCATOR)
    assert [(r["element_id"], r["name"]) for r in model.elements] == [
        ("id-1", "wrapped"),
        ("id-2", None),
    ]
    assert model.issues == []


def test_qualified_names_are_none_when_the_chain_is_not_fully_named() -> None:
    items = [
        {"@id": "root", "@type": "Package"},  # unnamed
        {"@id": "child", "@type": "PartUsage", "declaredName": "c", "owner": {"@id": "root"}},
        {"@id": "orphan", "@type": "PartUsage", "declaredName": "o", "owner": {"@id": "gone"}},
        {"@id": "loop1", "@type": "PartUsage", "declaredName": "l1", "owner": {"@id": "loop2"}},
        {"@id": "loop2", "@type": "PartUsage", "declaredName": "l2", "owner": {"@id": "loop1"}},
        {
            "@id": "given",
            "@type": "Package",
            "declaredName": "g",
            "qualifiedName": "Lib::G",
        },
        {"@id": "under", "@type": "PartUsage", "declaredName": "u", "owner": {"@id": "given"}},
        {"@id": "odd", "@type": "Package", "declaredName": "my pkg"},
        {"@id": "inodd", "@type": "PartUsage", "declaredName": "p", "owner": {"@id": "odd"}},
    ]
    model = normalize_items(items, LOCATOR)
    names = {row["element_id"]: row["qualified_name"] for row in model.elements}
    assert names["root"] is None
    assert names["child"] is None
    assert names["orphan"] is None
    assert names["loop1"] is None and names["loop2"] is None
    assert names["given"] == "Lib::G"
    assert names["under"] == "Lib::G::u"
    assert names["inodd"] == "'my pkg'::p"
    assert model.report["dangling_references"] >= 1


def test_dangling_relationship_ends_are_counted_and_kept() -> None:
    items = [
        {
            "@id": "r",
            "@type": "FeatureTyping",
            "source": [{"@id": "x"}],
            "target": [{"@id": "missing"}],
        },
        {"@id": "x", "@type": "PartUsage", "declaredName": "x"},
    ]
    model = normalize_items(items, LOCATOR)
    assert len(model.relationships) == 1
    assert model.report["dangling_references"] == 1


def test_relationship_kind_buckets() -> None:
    assert relationship_kind("SatisfyRequirementUsage") == "satisfy"
    assert relationship_kind("RequirementVerificationMembership") == "verify"
    assert relationship_kind("FeatureTyping") == "typing"
    assert relationship_kind("ReferenceSubsetting") == "subsetting"
    assert relationship_kind("Redefinition") == "redefinition"
    assert relationship_kind("FlowConnectionUsage") == "connection"
    assert relationship_kind("AllocationUsage") == "allocation"
    assert relationship_kind("Dependency") == "dependency"
    assert relationship_kind("FeatureMembership") == "membership"
    assert relationship_kind("Something") == "other"
    assert relationship_kind(None) == "other"


def test_role_fields_give_the_ends_when_source_and_target_are_absent() -> None:
    items = [
        {"@id": "f", "@type": "PartUsage", "declaredName": "f", "type": [{"@id": "d"}]},
        {"@id": "d", "@type": "PartDefinition", "declaredName": "d"},
        {
            "@id": "ft",
            "@type": "FeatureTyping",
            "typedFeature": {"@id": "f"},
            "type": {"@id": "d"},
        },
    ]
    model = normalize_items(items, LOCATOR)
    # Only the FeatureTyping yields a typing edge; the PartUsage's own derived
    # ``type`` list does not double it.
    assert [(e["source_id"], e["target_id"]) for e in _edges(model, "typing")] == [("f", "d")]


def test_parse_export_accepts_array_or_elements_object_and_rejects_the_rest() -> None:
    from backend.core.connectors.sources.sysml_v2.api import SysmlDataError

    assert parse_export(b'[{"@id": "a"}]') == [{"@id": "a"}]
    assert parse_export(b'{"elements": [{"@id": "a"}]}') == [{"@id": "a"}]
    with pytest.raises(SysmlDataError, match="JSON array"):
        parse_export(b'{"projects": []}')
    with pytest.raises(SysmlDataError, match="not valid JSON"):
        parse_export(b"<xml/>")
