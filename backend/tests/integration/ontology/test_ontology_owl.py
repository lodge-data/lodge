"""Integration tests for OWL/RDF import + export of the tenant
ontology library."""

from __future__ import annotations

import uuid

import pytest
from rdflib import OWL, RDF, RDFS, Graph, URIRef
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology import (
    CONFLICT_ERROR,
    CONFLICT_SKIP,
    DuplicateNameError,
    UnknownConflictPolicyError,
    deprecate_type_definition,
    tenant_namespace,
)
from backend.tests.integration.ontology.ontology_owl_helpers import (
    build_graph,
    create_relationship_type,
    create_type_definition,
    list_relationship_types,
    list_type_definitions,
    other_project,
    parse_graph,
    seed_basic_library,
)

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Service-layer: build_graph (export)
# ---------------------------------------------------------------------------


class TestBuildGraph:
    def test_emits_class_per_entity_type(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        seed_basic_library(db_session, tenant_id=tenant)
        graph = build_graph(db_session, tenant_id=tenant)
        ns = tenant_namespace(tenant)
        person = URIRef(f"{ns}types/person")
        org = URIRef(f"{ns}types/organization")
        assert (person, RDF.type, OWL.Class) in graph
        assert (org, RDF.type, OWL.Class) in graph

    def test_emits_label_and_comment(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        seed_basic_library(db_session, tenant_id=tenant)
        graph = build_graph(db_session, tenant_id=tenant)
        ns = tenant_namespace(tenant)
        person = URIRef(f"{ns}types/person")
        labels = list(graph.objects(person, RDFS.label))
        comments = list(graph.objects(person, RDFS.comment))
        assert any(str(o) == "Person" for o in labels)
        assert any(str(o) == "A natural person." for o in comments)

    def test_emits_datatype_property_per_property(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = project.id
        seed_basic_library(db_session, tenant_id=tenant)
        graph = build_graph(db_session, tenant_id=tenant)
        ns = tenant_namespace(tenant)
        email_iri = URIRef(f"{ns}types/person/properties/email")
        assert (email_iri, RDF.type, OWL.DatatypeProperty) in graph
        # rdfs:domain points back at the owning class.
        assert (email_iri, RDFS.domain, URIRef(f"{ns}types/person")) in graph

    def test_emits_object_property_for_relationship(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = project.id
        seed_basic_library(db_session, tenant_id=tenant)
        graph = build_graph(db_session, tenant_id=tenant)
        ns = tenant_namespace(tenant)
        rel = URIRef(f"{ns}relationships/employed_by")
        assert (rel, RDF.type, OWL.ObjectProperty) in graph
        # many_to_one is functional.
        assert (rel, RDF.type, OWL.FunctionalProperty) in graph
        # Domain + range pin to the entity-type IRIs.
        assert (rel, RDFS.domain, URIRef(f"{ns}types/person")) in graph
        assert (rel, RDFS.range, URIRef(f"{ns}types/organization")) in graph

    def test_wildcard_relationship_omits_domain_or_range(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = project.id
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="document",
            display_name="Document",
        )
        db_session.commit()
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="references",
            display_name="References",
            from_entity_type="document",
            to_entity_type="*",
            cardinality="many_to_many",
        )
        db_session.commit()
        graph = build_graph(db_session, tenant_id=tenant)
        ns = tenant_namespace(tenant)
        rel = URIRef(f"{ns}relationships/references")
        # Domain present, range absent.
        assert any(graph.objects(rel, RDFS.domain))
        assert not any(graph.objects(rel, RDFS.range))

    def test_deprecated_type_carries_owl_deprecated(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = project.id
        row = create_type_definition(
            db_session,
            tenant_id=tenant,
            name="legacy",
            display_name="Legacy",
        )
        db_session.commit()
        deprecate_type_definition(db_session, row.id)
        db_session.commit()
        graph = build_graph(db_session, tenant_id=tenant)
        ns = tenant_namespace(tenant)
        legacy = URIRef(f"{ns}types/legacy")
        assert any(graph.objects(legacy, OWL.deprecated))

    def test_null_tenant_uses_platform_namespace(
        self, db_session: Session, project: Project
    ) -> None:
        # Unscoped exports must mint disjoint IRIs from real
        # tenants — otherwise a cross-tenant triple-store merge
        # collides.
        ns = tenant_namespace(None)
        assert "platform/" in str(ns)
        assert "/None/" not in str(ns)


# ---------------------------------------------------------------------------
# Service-layer: parse_graph (import)
# ---------------------------------------------------------------------------


class TestParseGraph:
    def test_round_trip_preserves_classes_and_properties(
        self, db_session: Session, project: Project
    ) -> None:
        tenant_a = project.id
        tenant_b = other_project(db_session, project).id
        seed_basic_library(db_session, tenant_id=tenant_a)
        graph = build_graph(db_session, tenant_id=tenant_a)
        # Re-import into a clean tenant.
        report = parse_graph(
            db_session,
            tenant_id=tenant_b,
            graph=graph,
        )
        db_session.commit()
        assert set(report.types_created) == {"person", "organization"}
        assert set(report.relationships_created) == {"employed_by"}
        assert report.warnings == []
        # Re-fetched library matches.
        types = {t.name: t for t in list_type_definitions(db_session, tenant_id=tenant_b)}
        assert "person" in types and types["person"].display_name == "Person"
        assert types["person"].description == "A natural person."
        person_props = {p["name"]: p for p in types["person"].properties}
        assert person_props["email"]["type"] == "string"
        assert person_props["email"].get("required") is True
        assert person_props["year_of_birth"]["type"] == "number"

    def test_xsd_string_round_trips_to_string_not_enum(
        self, db_session: Session, project: Project
    ) -> None:
        # Regression: forward-map has both "string" and "enum"
        # pointing at xsd:string, so a naive `{v: k for k, v in
        # ...}` reverse build would land xsd:string → "enum",
        # which then trips validate_properties (enum requires
        # enum_values). xsd:string MUST round-trip to "string".
        tenant_a = project.id
        tenant_b = other_project(db_session, project).id
        create_type_definition(
            db_session,
            tenant_id=tenant_a,
            name="article",
            display_name="Article",
            properties=[{"name": "title", "type": "string", "temporal": False}],
        )
        db_session.commit()
        graph = build_graph(db_session, tenant_id=tenant_a)
        report = parse_graph(db_session, tenant_id=tenant_b, graph=graph)
        db_session.commit()
        assert "article" in report.types_created
        assert report.warnings == []
        types = {t.name: t for t in list_type_definitions(db_session, tenant_id=tenant_b)}
        title_prop = next(p for p in types["article"].properties if p["name"] == "title")
        assert title_prop["type"] == "string"

    def test_round_trip_preserves_relationship_cardinality(
        self, db_session: Session, project: Project
    ) -> None:
        tenant_a = project.id
        tenant_b = other_project(db_session, project).id
        seed_basic_library(db_session, tenant_id=tenant_a)
        graph = build_graph(db_session, tenant_id=tenant_a)
        parse_graph(db_session, tenant_id=tenant_b, graph=graph)
        db_session.commit()
        rels = list_relationship_types(db_session, tenant_id=tenant_b)
        emp = next(r for r in rels if r.name == "employed_by")
        assert emp.cardinality == "many_to_one"
        assert emp.from_entity_type == "person"
        assert emp.to_entity_type == "organization"

    def test_skip_policy_treats_collision_as_noop(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = project.id
        seed_basic_library(db_session, tenant_id=tenant)
        graph = build_graph(db_session, tenant_id=tenant)
        # Re-import into the SAME tenant.
        report = parse_graph(
            db_session,
            tenant_id=tenant,
            graph=graph,
            conflict_policy=CONFLICT_SKIP,
        )
        db_session.commit()
        assert report.types_created == []
        assert set(report.types_skipped) == {"person", "organization"}
        assert report.relationships_skipped == ["employed_by"]

    def test_error_policy_raises_on_first_collision(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = project.id
        seed_basic_library(db_session, tenant_id=tenant)
        graph = build_graph(db_session, tenant_id=tenant)
        with pytest.raises(DuplicateNameError):
            parse_graph(
                db_session,
                tenant_id=tenant,
                graph=graph,
                conflict_policy=CONFLICT_ERROR,
            )

    def test_unknown_conflict_policy_rejected(self, db_session: Session, project: Project) -> None:
        with pytest.raises(UnknownConflictPolicyError):
            parse_graph(
                db_session,
                tenant_id=uuid.uuid4(),
                graph=Graph(),
                conflict_policy="merge",
            )

    def test_invalid_local_name_warned_not_raised(
        self, db_session: Session, project: Project
    ) -> None:
        # A foreign OWL graph with a class IRI under our namespace
        # but with a non-snake_case local name must NOT crash the
        # importer. The class is skipped + warning logged.
        tenant = project.id
        ns = tenant_namespace(tenant)
        graph = Graph()
        bad_class = URIRef(f"{ns}types/Person With Space")
        graph.add((bad_class, RDF.type, OWL.Class))
        report = parse_graph(db_session, tenant_id=tenant, graph=graph)
        assert report.types_created == []
        assert any("invalid local name" in w for w in report.warnings)

    def test_deprecation_survives_round_trip(self, db_session: Session, project: Project) -> None:
        # Round-trip: seed with a deprecated type → export →
        # parse into a clean tenant. Deprecation must be
        # re-applied; without it, deprecated types silently
        # come back to life on every export/import cycle.
        from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition

        tenant_a = project.id
        tenant_b = other_project(db_session, project).id
        row = create_type_definition(
            db_session,
            tenant_id=tenant_a,
            name="legacy",
            display_name="Legacy",
        )
        db_session.commit()
        deprecate_type_definition(db_session, row.id)
        db_session.commit()
        graph = build_graph(db_session, tenant_id=tenant_a)
        parse_graph(db_session, tenant_id=tenant_b, graph=graph)
        db_session.commit()
        types_b = list_type_definitions(
            db_session,
            tenant_id=tenant_b,
            include_deprecated=True,
        )
        legacy_b = next(t for t in types_b if t.name == "legacy")
        # Defensive narrow before .deprecated_at access.
        assert isinstance(legacy_b, EntityTypeDefinition)
        assert legacy_b.deprecated_at is not None

    def test_iri_smuggling_rejected_outside_namespace(
        self, db_session: Session, project: Project
    ) -> None:
        # Crafted IRI from a foreign namespace that LOOKS like
        # ours after the rfind — must be rejected by the prefix
        # check, not "smuggled" through as ``injected``.
        tenant = project.id
        graph = Graph()
        smuggled = URIRef("https://attacker.example/ontology/types/evil/types/injected")
        graph.add((smuggled, RDF.type, OWL.Class))
        report = parse_graph(db_session, tenant_id=tenant, graph=graph)
        # Must NOT have created or warned-about ``injected``.
        assert report.types_created == []
        assert all("injected" not in w for w in report.warnings)
        # And no row landed.
        rows = list_type_definitions(db_session, tenant_id=tenant)
        assert all(r.name != "injected" for r in rows)

    def test_foreign_iris_outside_namespace_ignored(
        self, db_session: Session, project: Project
    ) -> None:
        # An RDF document mostly composed of OBO Foundry classes —
        # the importer must not try to ingest IRIs from foreign
        # namespaces (they don't fit our local-name keying).
        tenant = project.id
        graph = Graph()
        foreign = URIRef("http://purl.obolibrary.org/obo/GO_0008150")
        graph.add((foreign, RDF.type, OWL.Class))
        report = parse_graph(db_session, tenant_id=tenant, graph=graph)
        assert report.types_created == []
        assert report.types_skipped == []
        # No noisy warnings either — silent skip is correct here
        # because foreign IRIs are an expected feature of merged
        # graphs, not a malformed input.
        assert report.warnings == []
