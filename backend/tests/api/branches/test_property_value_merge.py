"""Value-alias flywheel: one merge decision canonicalizes the filter surface."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.parsing import parse_property_value
from backend.modules.ontology.property_values.service import sync_entity_property_values


def test_string_values_normalize_through_value_aliases() -> None:
    parsed = parse_property_value(
        "Wisconsin",
        value_type="string",
        value_aliases={"wisconsin": "WI", "wis.": "WI"},
    )
    assert parsed.value_text == "WI"
    assert parsed.raw_text == "Wisconsin"  # display keeps the document's words

    # Case-insensitive alias match; unmatched values pass through untouched.
    assert (
        parse_property_value(
            "WISCONSIN", value_type="string", value_aliases={"wisconsin": "WI"}
        ).value_text
        == "WI"
    )
    assert (
        parse_property_value(
            "Minnesota", value_type="string", value_aliases={"wisconsin": "WI"}
        ).value_text
        == "Minnesota"
    )


def _seed_entities(db_session: Session, project: Project) -> list[Entity]:
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="state",
            value_type="string",
        )
    )
    db_session.flush()
    entities = []
    for name, state in (
        ("St. James", "Wisconsin"),
        ("St. Paul", "WI"),
        ("Holy Family", "wisconsin"),
        ("St. Olaf", "MN"),
    ):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="parish",
            canonical_name=name,
            aliases=[name],
            properties={"state": state},
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        sync_entity_property_values(db_session, entity)
        entities.append(entity)
    db_session.commit()
    return entities


def test_merge_canonicalizes_filter_surface_and_keeps_display_verbatim(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities = _seed_entities(db_session, project)

    response = admin_client.post(
        "/api/admin/ontology/property-values/merge",
        json={
            "project_id": str(project.id),
            "property_name": "state",
            "canonical_value": "WI",
            "values": ["Wisconsin", "wisconsin", "WI"],
        },
    )
    assert response.status_code == 200, response.text
    from backend.modules.asset_graph.assets.network_graph_projection import (
        latest_network_projection_execution,
    )

    queued = latest_network_projection_execution(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    assert queued is not None and queued.status == "queued"

    body = response.json()
    assert body["aliases_learned"] == 1  # 'wisconsin' folds both spellings
    assert body["entities_resynced"] >= 1

    db_session.expire_all()
    rows = db_session.exec(
        select(OntologyPropertyValue).where(
            col(OntologyPropertyValue.project_id) == project.id,
            col(OntologyPropertyValue.property_name) == "state",
        )
    ).all()
    by_entity = {row.entity_id: row for row in rows}
    # Every Wisconsin spelling now filters as WI...
    assert by_entity[entities[0].id].value_text == "WI"
    assert by_entity[entities[2].id].value_text == "WI"
    # ...while the display model keeps the document's verbatim value.
    assert by_entity[entities[0].id].raw_text == "Wisconsin"
    fresh = db_session.get(Entity, entities[0].id)
    assert fresh is not None and fresh.properties == {"state": "Wisconsin"}
    # Untouched values stay untouched.
    assert by_entity[entities[3].id].value_text == "MN"

    # The definition learned the aliases: FUTURE extractions normalize too.
    definition = db_session.exec(
        select(OntologyPropertyDefinition).where(
            col(OntologyPropertyDefinition.project_id) == project.id,
            col(OntologyPropertyDefinition.name) == "state",
        )
    ).one()
    assert definition.value_aliases == {"wisconsin": "WI"}

    # And the typed filter finds all three via the canonical value.
    entity_facets = admin_client.get(
        f"/api/ontology/entities?project_id={project.id}&prop=state:eq:WI"
    )
    assert entity_facets.status_code == 200
    names = {row.get("canonical_name") or row.get("name") for row in entity_facets.json()}
    assert names == {"St. James", "St. Paul", "Holy Family"}


def test_merge_validation_errors(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_entities(db_session, project)
    # Unknown property -> 404
    response = admin_client.post(
        "/api/admin/ontology/property-values/merge",
        json={
            "project_id": str(project.id),
            "property_name": "nope",
            "canonical_value": "WI",
            "values": ["Wisconsin"],
        },
    )
    assert response.status_code == 404
    # Only the exact canonical spelling itself -> 422 (nothing to merge)...
    response = admin_client.post(
        "/api/admin/ontology/property-values/merge",
        json={
            "project_id": str(project.id),
            "property_name": "state",
            "canonical_value": "WI",
            "values": ["WI"],
        },
    )
    assert response.status_code == 422
    # ...but a CASE VARIANT of the canonical is a real merge: 'wi' rows never
    # normalize to 'WI' without an alias entry.
    response = admin_client.post(
        "/api/admin/ontology/property-values/merge",
        json={
            "project_id": str(project.id),
            "property_name": "state",
            "canonical_value": "WI",
            "values": ["wi"],
        },
    )
    assert response.status_code == 200
    assert response.json()["aliases_learned"] == 1


def test_list_property_definitions_includes_value_aliases(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_entities(db_session, project)
    admin_client.post(
        "/api/admin/ontology/property-values/merge",
        json={
            "project_id": str(project.id),
            "property_name": "state",
            "canonical_value": "WI",
            "values": ["Wisconsin"],
        },
    )
    response = admin_client.get(f"/api/admin/ontology/property-definitions?project_id={project.id}")
    assert response.status_code == 200, response.text
    by_name = {row["name"]: row for row in response.json()}
    assert by_name["state"]["value_aliases"] == {"wisconsin": "WI"}


def test_merge_proposals_group_case_and_punctuation_variants(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """Proposals are a deterministic QUERY: casefold + punctuation-scrub
    groups with 2+ spellings, suggested canonical = most observed."""
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="city",
            value_type="string",
        )
    )
    db_session.flush()
    for name, city in (
        ("A", "St. Paul"),
        ("B", "St Paul"),
        ("C", "St. Paul"),
        ("D", "DULUTH"),
        ("E", "Duluth"),
        ("F", "Madison"),
    ):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="parish",
            canonical_name=name,
            aliases=[name],
            properties={"city": city},
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        sync_entity_property_values(db_session, entity)
    db_session.commit()

    response = admin_client.get(
        f"/api/admin/ontology/property-values/merge-proposals?project_id={project.id}"
    )
    assert response.status_code == 200, response.text
    assert response.headers["X-Lodge-Merge-Proposals-Preview"] == "true"
    assert response.headers["X-Lodge-Merge-Proposals-Distinct-Value-Limit"] == "50000"
    assert f"project_id={project.id}" in response.headers["Link"]
    proposals = [p for p in response.json() if p["property_name"] == "city"]
    by_canonical = {p["suggested_canonical"]: p for p in proposals}
    # St. Paul (2) beats St Paul (1); mixed punctuation -> punctuation_variants
    st_paul = by_canonical["St. Paul"]
    assert {v["value"] for v in st_paul["values"]} == {"St. Paul", "St Paul"}
    assert st_paul["reason"] == "punctuation_variants"
    # DULUTH/Duluth differ only by case
    duluth = next(p for p in proposals if p["reason"] == "case_variants")
    assert {v["value"] for v in duluth["values"]} == {"DULUTH", "Duluth"}
    # Singletons (Madison) never propose
    assert all("Madison" not in {v["value"] for v in p["values"]} for p in proposals)


def test_chained_and_reversed_merges_flatten_the_alias_map(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """Chains (wisc.->Wisconsin then Wisconsin->WI) must re-point old targets
    so every spelling lands on the FINAL canonical; reversals must not leave a
    2-cycle - the operator's newest decision wins for all rows."""
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="state",
            value_type="string",
        )
    )
    db_session.flush()
    spellings = ["Wisc.", "Wisconsin", "WI"]
    entities = []
    for index, spelling in enumerate(spellings):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="parish",
            canonical_name=f"P{index}",
            aliases=[f"P{index}"],
            properties={"state": spelling},
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        sync_entity_property_values(db_session, entity)
        entities.append(entity)
    db_session.commit()

    def merge(canonical, values):
        response = admin_client.post(
            "/api/admin/ontology/property-values/merge",
            json={
                "project_id": str(project.id),
                "property_name": "state",
                "canonical_value": canonical,
                "values": values,
            },
        )
        assert response.status_code == 200, response.text

    def value_texts():
        db_session.expire_all()
        rows = db_session.exec(
            select(OntologyPropertyValue).where(
                col(OntologyPropertyValue.project_id) == project.id,
                col(OntologyPropertyValue.property_name) == "state",
            )
        ).all()
        return {row.entity_id: row.value_text for row in rows}

    # Chain: Wisc. -> Wisconsin, then Wisconsin -> WI.
    merge("Wisconsin", ["Wisc."])
    merge("WI", ["Wisconsin"])
    assert set(value_texts().values()) == {"WI"}
    definition = db_session.exec(
        select(OntologyPropertyDefinition).where(
            col(OntologyPropertyDefinition.project_id) == project.id,
            col(OntologyPropertyDefinition.name) == "state",
        )
    ).one()
    # Single-hop map, every entry pointing at the final canonical.
    assert definition.value_aliases == {"wisc.": "WI", "wisconsin": "WI"}

    # Reversal: the operator changes their mind - everything back to Wisconsin.
    merge("Wisconsin", ["WI"])
    db_session.expire_all()
    assert set(value_texts().values()) == {"Wisconsin"}
    definition = db_session.exec(
        select(OntologyPropertyDefinition).where(
            col(OntologyPropertyDefinition.project_id) == project.id,
            col(OntologyPropertyDefinition.name) == "state",
        )
    ).one()
    # No 2-cycle: nothing keyed by the canonical points ELSEWHERE. The
    # self-normalizing entry (wisconsin -> Wisconsin) stays deliberately -
    # it folds case variants of the canonical itself, same as a case-variant
    # merge would learn.
    assert definition.value_aliases == {
        "wisc.": "Wisconsin",
        "wi": "Wisconsin",
        "wisconsin": "Wisconsin",
    }


def test_merge_rejects_non_text_value_types(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="founded_year",
            value_type="number",
        )
    )
    db_session.commit()
    response = admin_client.post(
        "/api/admin/ontology/property-values/merge",
        json={
            "project_id": str(project.id),
            "property_name": "founded_year",
            "canonical_value": "1871",
            "values": ["1871.0"],
        },
    )
    assert response.status_code == 422


def test_case_variant_merge_survives_the_cycle_guard(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """The alias key for a case-variant merge IS the canonical's lowercase
    ('DE PERE' -> 'De Pere' keys as 'de pere'). The anti-cycle guard must not
    pop it - that silently undid the merge while reporting success (field bug:
    proposals persisted after merging)."""
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="city",
            value_type="string",
        )
    )
    db_session.flush()
    for name, city in (("A", "De Pere"), ("B", "De Pere"), ("C", "DE PERE")):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="parish",
            canonical_name=name,
            aliases=[name],
            properties={"city": city},
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        sync_entity_property_values(db_session, entity)
    db_session.commit()

    response = admin_client.post(
        "/api/admin/ontology/property-values/merge",
        json={
            "project_id": str(project.id),
            "property_name": "city",
            "canonical_value": "De Pere",
            "values": ["DE PERE"],
        },
    )
    assert response.status_code == 200, response.text

    db_session.expire_all()
    definition = db_session.exec(
        select(OntologyPropertyDefinition).where(
            col(OntologyPropertyDefinition.project_id) == project.id,
            col(OntologyPropertyDefinition.name) == "city",
        )
    ).one()
    # The alias SURVIVES: the entry points at the canonical, which is the
    # merge itself, not a cycle.
    assert definition.value_aliases == {"de pere": "De Pere"}

    rows = db_session.exec(
        select(OntologyPropertyValue).where(
            col(OntologyPropertyValue.project_id) == project.id,
            col(OntologyPropertyValue.property_name) == "city",
        )
    ).all()
    assert {row.value_text for row in rows} == {"De Pere"}

    # And the proposal group converges away.
    proposals = admin_client.get(
        f"/api/admin/ontology/property-values/merge-proposals?project_id={project.id}"
    ).json()
    assert all(p["property_name"] != "city" for p in proposals)


def _seed_city_spellings(db_session: Session, project: Project) -> None:
    for property_name in ("city", "county"):
        db_session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=property_name,
                value_type="string",
            )
        )
    db_session.flush()
    for name, city, county in (
        ("A", "St. Paul", "Ramsey"),
        ("B", "St Paul", "RAMSEY"),
        ("C", "Duluth", "St. Louis"),
    ):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="parish",
            canonical_name=name,
            aliases=[name],
            properties={"city": city, "county": county},
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        sync_entity_property_values(db_session, entity)
    db_session.commit()


def test_proposals_past_the_inline_deadline_answer_503_and_queue_the_refresh(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A scan that cannot finish inline never holds the request: 503 + Retry-After."""
    from backend.modules.ontology.property_values import merge_proposal_cache
    from backend.workers import property_merge_proposals

    _seed_city_spellings(db_session, project)
    queued: list[str] = []
    monkeypatch.setattr(merge_proposal_cache, "SHARED_INLINE_BUDGET_SECONDS", 0.0)
    monkeypatch.setattr(
        property_merge_proposals.refresh_merge_proposals_actor, "send", queued.append
    )

    response = admin_client.get(
        f"/api/admin/ontology/property-values/merge-proposals?project_id={project.id}"
    )

    assert response.status_code == 503, response.text
    assert response.headers["Retry-After"] == str(merge_proposal_cache.RETRY_AFTER_SECONDS)
    assert queued == [str(project.id)]


def test_the_distinct_value_bound_spans_properties_in_name_order(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Grouping runs one property at a time; the bound stops the walk across them."""
    from backend.modules.ontology.property_values import merge as merge_mod

    _seed_city_spellings(db_session, project)
    monkeypatch.setattr(merge_mod, "_PROPOSAL_DISTINCT_VALUE_BOUND", 3)

    proposals = merge_mod.compute_merge_proposals(db_session, project)

    # "city" holds the first three distinct values, so "county" is never read.
    assert [p["property_name"] for p in proposals] == ["city"]
    assert {v["value"] for v in proposals[0]["values"]} == {"St. Paul", "St Paul"}


def test_a_scan_out_of_time_raises_instead_of_running_on(
    db_session: Session, project: Project
) -> None:
    import time

    from backend.modules.ontology.property_values import merge as merge_mod

    _seed_city_spellings(db_session, project)

    with pytest.raises(merge_mod.MergeProposalsDeadline):
        merge_mod.compute_merge_proposals(db_session, project, deadline=time.monotonic() - 1)
