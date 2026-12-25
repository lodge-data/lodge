"""The ontology names an app's code mentions and a public read's arguments name."""

from __future__ import annotations

import gzip

import pytest
from pydantic import BaseModel

from backend.modules.public_apps.app_data.code_scan import (
    MAX_SCANNED_BYTES,
    BundleTooLarge,
    scan_bundle,
    scan_source_files,
    scan_text,
)
from backend.modules.public_apps.type_reads import (
    MAX_NAMES_PER_READ,
    TypeRead,
    pending_type_reads,
    reads_of_call,
    reset_throttle,
)


def test_sdk_options_name_types_and_properties_in_source_and_minified_code() -> None:
    source = """
      listEntities({ entityType: 'person', fields: ["given_name", 'team'], prop: ["age:gte:18"] });
      traverseRelationships({relationshipTypes: [`plays_for`, "coaches"], entityTypes: ["team"]});
      listEntities({ relatedEntityType: "team", orderBy: "joined_on:desc" });
    """
    minified = (
        'n.listEntities({entityType:"venue",relationshipType:"hosts",snapshotFields:["cap"]})'
    )
    names = scan_text(source + minified)
    assert names.entity_types == {"person", "team", "venue"}
    assert names.relationship_types == {"plays_for", "coaches", "hosts"}
    assert names.properties == {"given_name", "team", "age", "joined_on", "cap"}


def test_raw_http_reads_and_snake_case_bodies_are_found() -> None:
    names = scan_text(
        "fetch(`/api/ontology/entities?entity_type=game&limit=5`);"
        ' post({ relationship_type: "scored_in", related_prop: ["minutes:gt:10"] })'
    )
    assert names.entity_types == {"game"}
    assert names.relationship_types == {"scored_in"}
    assert names.properties == {"minutes"}


def test_names_built_at_run_time_are_not_guessed() -> None:
    names = scan_text("listEntities({ entityType: `${kind}_row`, entityType2: kind })")
    assert names.entity_types == set()


def test_only_code_files_are_scanned() -> None:
    names = scan_source_files(
        {"src/App.tsx": 'x({entityType: "player"})', "README.md": 'x({entityType: "doc"})'}
    )
    assert names.entity_types == {"player"}


def test_helper_wrappers_taking_entity_or_relationship_type_are_found() -> None:
    files = {
        "src/lib/loader.ts": """
          export async function readObjects(entityType: string) {
            return listEntities({ entityType, limit: 100 });
          }
          export const readLinks = async (relationshipType: string) =>
            listRelationships({ relationshipType });
        """,
        "src/App.tsx": """
          readObjects('career_network_job_posting');
          readObjects("career_network_scan_note");
          readLinks('touchpoint_with_coach');
        """,
    }
    names = scan_source_files(files)
    assert names.entity_types == {"career_network_job_posting", "career_network_scan_note"}
    assert names.relationship_types == {"touchpoint_with_coach"}


def test_a_bundle_is_scanned_and_an_oversized_one_refused() -> None:
    assert scan_bundle(gzip.compress(b'a({entityType:"team"})')).entity_types == {"team"}
    with pytest.raises(BundleTooLarge):
        scan_bundle(gzip.compress(b" " * (MAX_SCANNED_BYTES + 1)))


class _Body(BaseModel):
    relationship_types: list[str]
    entity_types: list[str] | None = None


def test_a_read_names_its_types_and_the_properties_of_its_entity_type() -> None:
    reads = reads_of_call(
        {
            "entity_type": " person ",
            "fields": ["given_name"],
            "prop": ["age:gte:18"],
            "order_by": "joined_on:desc",
            "related_entity_type": "team",
            "related_prop": ["city:eq:Madison"],
            "relationship_type": "plays_for",
            "limit": 50,
        }
    )
    assert reads == sorted(
        [
            TypeRead("entity_type", "person"),
            TypeRead("entity_type", "team"),
            TypeRead("relationship_type", "plays_for"),
            TypeRead("entity_type", "person", "given_name"),
            TypeRead("entity_type", "person", "age"),
            TypeRead("entity_type", "person", "joined_on"),
            TypeRead("entity_type", "team", "city"),
        ]
    )


def test_a_request_body_names_types_too() -> None:
    reads = reads_of_call({"body": _Body(relationship_types=["plays_for"], entity_types=["team"])})
    assert reads == [
        TypeRead("entity_type", "team"),
        TypeRead("relationship_type", "plays_for"),
    ]


def test_properties_without_an_entity_type_belong_to_nothing() -> None:
    assert reads_of_call({"fields": ["given_name"]}) == []


def test_one_read_contributes_a_bounded_number_of_names() -> None:
    reads = reads_of_call({"entity_type": "person", "fields": [f"f{i}" for i in range(500)]})
    assert len(reads) == MAX_NAMES_PER_READ


def test_the_same_read_is_written_once_per_refresh_window() -> None:
    import uuid

    reset_throttle()
    call = {"entity_type": "person"}
    ids = {"publication_id": uuid.uuid4(), "tenant_id": None, "project_id": uuid.uuid4()}
    first = pending_type_reads(**ids, call=call)
    assert first is not None and len(first.keys) == 1
    assert pending_type_reads(**ids, call=call) is None
    reset_throttle()
    assert pending_type_reads(**ids, call=call) is not None
