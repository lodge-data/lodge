"""Stratum- and family-aware candidate comparability for entity resolution.

Resolution no longer partitions candidates by exact entity type. These tests
pin the policy (:mod:`backend.modules.ontology.identity_resolution.type_scope`)
and prove both blocking systems + the commit-merge guard honour it:

* a world type is comparable with its rigid family (same DAG root, same
  person-like class), so a parish and an organization block together;
* person / place families never mix with the organization family;
* operational types never become candidates;
* a project with no stratum data behaves exactly as before (same-type-only);
* the commit-merge guard allows same-family cross-type merges, blocks
  cross-family ones.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    _blocked_candidate_pairs_from_db,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
    EMBEDDING_DIMENSION,
    embedding_blocked_candidate_pairs,
    refresh_entity_embeddings,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    ALL_WORLD,
    candidate_type_scope,
    comparable_entity_types,
    non_world_entity_types,
    same_rigid_family,
    world_entity_types,
)

MODEL_VERSION = "type-scope-test-v1"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _type(
    session: Session,
    project: Project,
    name: str,
    *,
    stratum: str = STRATUM_WORLD,
    parent_type: str | None = None,
) -> EntityTypeDefinition:
    row = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.title(),
        stratum=stratum,
        parent_type=parent_type,
    )
    session.add(row)
    session.flush()
    return row


def _entity(session: Session, project: Project, entity_type: str, name: str) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )
    session.add(row)
    session.flush()
    return row


def _seed_diocese_ontology(session: Session, project: Project) -> None:
    """A small stratified ontology: an org family, a person family, a place
    family, plus one non-world (operational) type."""

    _type(session, project, "organization")
    _type(session, project, "parish", parent_type="organization")
    _type(session, project, "school", parent_type="organization")
    _type(session, project, "diocese", parent_type="parish")  # grandchild of org
    _type(session, project, "person")
    _type(session, project, "priest", parent_type="person")
    _type(session, project, "place")
    _type(session, project, "city", parent_type="place")
    _type(session, project, "campaign", stratum=STRATUM_OPERATIONAL)


def _kwargs(project: Project) -> dict:
    return {"tenant_id": project.tenant_id, "project_id": project.id}


# ---------------------------------------------------------------------------
# comparable_entity_types policy
# ---------------------------------------------------------------------------


def test_comparable_entity_types_is_the_org_family(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    family = comparable_entity_types(db_session, **_kwargs(project), entity_type="parish")
    # The whole organization-rooted family (parish walks parish->organization,
    # diocese walks diocese->parish->organization) blocks together.
    assert family == frozenset({"organization", "parish", "school", "diocese"})
    # ... and it never drags in a person or a place.
    assert "person" not in family
    assert "priest" not in family
    assert "place" not in family
    assert "city" not in family


def test_comparable_is_symmetric_across_the_family(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    org = comparable_entity_types(db_session, **_kwargs(project), entity_type="organization")
    parish = comparable_entity_types(db_session, **_kwargs(project), entity_type="parish")
    assert org == parish == frozenset({"organization", "parish", "school", "diocese"})


def test_universal_world_root_keeps_rigid_branches_separate(
    db_session: Session, project: Project
) -> None:
    _type(db_session, project, "world_object")
    _type(db_session, project, "place", parent_type="world_object")
    _type(db_session, project, "site", parent_type="place")
    _type(db_session, project, "facility", parent_type="site")
    _type(db_session, project, "food_facility", parent_type="facility")
    _type(db_session, project, "offering", parent_type="world_object")
    _type(db_session, project, "product", parent_type="offering")
    _type(db_session, project, "food_product", parent_type="product")
    _type(db_session, project, "external_event", parent_type="world_object")
    _type(db_session, project, "recall", parent_type="external_event")

    facility_family = comparable_entity_types(
        db_session, **_kwargs(project), entity_type="food_facility"
    )

    assert facility_family == frozenset({"place", "site", "facility", "food_facility"})
    assert "food_product" not in facility_family
    assert "recall" not in facility_family
    assert not same_rigid_family(
        db_session,
        **_kwargs(project),
        left_entity_type="food_facility",
        right_entity_type="food_product",
    )


def test_person_and_place_families_never_mix_with_org(
    db_session: Session, project: Project
) -> None:
    _seed_diocese_ontology(db_session, project)
    person = comparable_entity_types(db_session, **_kwargs(project), entity_type="person")
    place = comparable_entity_types(db_session, **_kwargs(project), entity_type="place")
    assert "organization" not in person and "parish" not in person
    assert "organization" not in place and "parish" not in place
    # place is its own family (place + city), person its own (person + priest).
    assert place == frozenset({"place", "city"})


def test_person_like_backstop_excludes_org_sharing_a_root(
    db_session: Session, project: Project
) -> None:
    # Even a mis-parented DAG (an org type placed under person) must not pull a
    # person-like type into a non-person family: the person-like hard boundary
    # keeps them apart despite the shared root.
    _type(db_session, project, "person")
    _type(db_session, project, "author", parent_type="person")  # author is person-like
    _type(db_session, project, "committee", parent_type="person")  # not person-like
    committee = comparable_entity_types(db_session, **_kwargs(project), entity_type="committee")
    author = comparable_entity_types(db_session, **_kwargs(project), entity_type="author")
    assert "author" not in committee  # person-like never joins a non-person family
    assert "committee" not in author


def test_non_world_types_are_never_comparable(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    for name, stratum in (
        ("campaign", STRATUM_OPERATIONAL),
        ("email_draft", STRATUM_OPERATIONAL),
        ("opportunity", STRATUM_OPERATIONAL),
    ):
        if name != "campaign":
            _type(db_session, project, name, stratum=stratum)
        assert (
            comparable_entity_types(db_session, **_kwargs(project), entity_type=name)
            == frozenset()
        )


def test_pre_stratification_is_same_type_only(db_session: Session, project: Project) -> None:
    # No type registry at all -> unchanged behaviour: a type is comparable only
    # with itself.
    assert comparable_entity_types(
        db_session, **_kwargs(project), entity_type="parish"
    ) == frozenset({"parish"})


def test_unregistered_type_is_same_type_only(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    # A type with no definition row (stratum unknown) stays conservative.
    assert comparable_entity_types(
        db_session, **_kwargs(project), entity_type="mystery"
    ) == frozenset({"mystery"})


def test_wildcard_is_all_world(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    assert comparable_entity_types(db_session, **_kwargs(project), entity_type="*") is ALL_WORLD


def test_world_and_non_world_type_sets(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    assert non_world_entity_types(db_session, **_kwargs(project)) == frozenset({"campaign"})
    assert "campaign" not in world_entity_types(db_session, **_kwargs(project))
    assert "parish" in world_entity_types(db_session, **_kwargs(project))


# ---------------------------------------------------------------------------
# candidate_type_scope (the SQL-binding view)
# ---------------------------------------------------------------------------


def test_candidate_type_scope_concrete_family(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    scope = candidate_type_scope(db_session, **_kwargs(project), entity_type="parish")
    assert scope.all_world is False
    assert scope.is_empty is False
    assert set(scope.comparable) == {"organization", "parish", "school", "diocese"}


def test_candidate_type_scope_non_world_is_empty(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    scope = candidate_type_scope(db_session, **_kwargs(project), entity_type="campaign")
    assert scope.is_empty is True
    assert scope.comparable == ()


def test_candidate_type_scope_wildcard_excludes_non_world(
    db_session: Session, project: Project
) -> None:
    _seed_diocese_ontology(db_session, project)
    scope = candidate_type_scope(db_session, **_kwargs(project), entity_type="*")
    assert scope.all_world is True
    assert set(scope.excluded_non_world) == {"campaign"}


# ---------------------------------------------------------------------------
# System B: SQL name blocking
# ---------------------------------------------------------------------------


def _sql_pairs(db_session: Session, project: Project, entity_type_name: str):
    return _blocked_candidate_pairs_from_db(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name,
        weak_namespaces=set(),
        max_block_size=200,
        max_candidate_pairs=100,
    ).pair_keys


def _pair(a: Entity, b: Entity) -> str:
    return ":".join(sorted([str(a.id), str(b.id)]))


def test_sql_blocking_generates_cross_type_pair_in_family(
    db_session: Session, project: Project
) -> None:
    _seed_diocese_ontology(db_session, project)
    parish = _entity(db_session, project, "parish", "Holy Spirit")
    org = _entity(db_session, project, "organization", "Holy Spirit")
    person = _entity(db_session, project, "person", "Holy Spirit")

    pairs = _sql_pairs(db_session, project, "parish")
    # The parish and the organization (same name, same family) block together.
    assert _pair(parish, org) in pairs
    # The person named "Holy Spirit" is a different family -> never dragged in.
    assert all(str(person.id) not in key for key in pairs)


def test_sql_blocking_does_not_cross_families(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    # Two same-name entities in different FAMILIES must not pair.
    person = _entity(db_session, project, "person", "Trinity")
    place = _entity(db_session, project, "place", "Trinity")
    pairs = _sql_pairs(db_session, project, "person")
    assert all(str(place.id) not in key for key in pairs)
    assert _pair(person, place) not in pairs


def test_sql_blocking_excludes_non_world_entities(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    # A non-world (operational) scope produces no candidates at all...
    _entity(db_session, project, "campaign", "Holy Spirit")
    _entity(db_session, project, "campaign", "Holy Spirit")
    assert _sql_pairs(db_session, project, "campaign") == []
    # ... and the wildcard scope never blocks operational entities either.
    wildcard_pairs = _blocked_candidate_pairs_from_db(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        weak_namespaces=set(),
        max_block_size=200,
        max_candidate_pairs=100,
    )
    # Only the two campaign entities share a name; excluding them leaves nothing.
    assert wildcard_pairs.pair_keys == []


def test_sql_blocking_pre_stratification_is_same_type_only(
    db_session: Session, project: Project
) -> None:
    # No type registry: a parish scope pairs only same-type parishes, never the
    # organization -- exactly as before stratification.
    parish = _entity(db_session, project, "parish", "Holy Spirit")
    other_parish = _entity(db_session, project, "parish", "Holy Spirit")
    org = _entity(db_session, project, "organization", "Holy Spirit")
    pairs = _sql_pairs(db_session, project, "parish")
    assert _pair(parish, other_parish) in pairs
    assert all(str(org.id) not in key for key in pairs)


# ---------------------------------------------------------------------------
# System B: embedding ANN blocking
# ---------------------------------------------------------------------------


def _vector(seed: float) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSION
    vector[0] = 1.0
    vector[1] = seed
    return vector


def _embed_by_name(vectors_by_name: dict[str, list[float]]):
    def _embed(texts: list[str]) -> list[list[float]]:
        return [vectors_by_name[text.split(" | ")[0]] for text in texts]

    return _embed


def test_embedding_blocking_generates_cross_type_pair_in_family(
    db_session: Session, project: Project
) -> None:
    _seed_diocese_ontology(db_session, project)
    # A parish and an organization with different names but near-identical
    # vectors (the encoder's job); a same-family school sits far away and a
    # person sits far away too.
    parish = _entity(db_session, project, "parish", "Holy Spirit")
    org = _entity(db_session, project, "organization", "Holy Spirit Church")
    person = _entity(db_session, project, "person", "Holy Spirit")
    vectors_by_name = {
        "Holy Spirit": _vector(0.001),
        "Holy Spirit Church": _vector(0.002),
    }
    refresh_entity_embeddings(
        db_session,
        _embed_by_name(vectors_by_name),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="parish",
        model_version=MODEL_VERSION,
    )
    result = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="parish",
        model_version=MODEL_VERSION,
        safety_cap=10,
        max_distance=0.5,
        max_candidate_pairs=100,
    )
    assert _pair(parish, org) in result.pair_keys
    # The person's vector was never embedded (out of the parish family), so it
    # cannot appear.
    assert all(str(person.id) not in key for key in result.pair_keys)


def test_embedding_blocking_non_world_scope_is_empty(
    db_session: Session, project: Project
) -> None:
    _seed_diocese_ontology(db_session, project)
    _entity(db_session, project, "campaign", "Holy Spirit")
    result = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="campaign",
        model_version=MODEL_VERSION,
        safety_cap=10,
        max_distance=0.5,
        max_candidate_pairs=100,
    )
    assert result.pair_keys == []


# ---------------------------------------------------------------------------
# Commit-merge guard (System A)
# ---------------------------------------------------------------------------


def test_same_rigid_family_allows_within_family_cross_type(
    db_session: Session, project: Project
) -> None:
    _seed_diocese_ontology(db_session, project)
    assert same_rigid_family(
        db_session,
        **_kwargs(project),
        left_entity_type="parish",
        right_entity_type="organization",
    )
    # identical types are trivially the same family
    assert same_rigid_family(
        db_session,
        **_kwargs(project),
        left_entity_type="parish",
        right_entity_type="parish",
    )


def test_same_rigid_family_blocks_across_families(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    assert not same_rigid_family(
        db_session,
        **_kwargs(project),
        left_entity_type="person",
        right_entity_type="organization",
    )
    assert not same_rigid_family(
        db_session,
        **_kwargs(project),
        left_entity_type="parish",
        right_entity_type="place",
    )


def test_same_rigid_family_pre_stratification_only_identical(
    db_session: Session, project: Project
) -> None:
    # No registry: only identical types merge (unchanged behaviour).
    assert same_rigid_family(
        db_session,
        **_kwargs(project),
        left_entity_type="parish",
        right_entity_type="parish",
    )
    assert not same_rigid_family(
        db_session,
        **_kwargs(project),
        left_entity_type="parish",
        right_entity_type="organization",
    )


def test_same_rigid_family_blocks_non_world(db_session: Session, project: Project) -> None:
    _seed_diocese_ontology(db_session, project)
    # An operational type is not comparable with anything, not even a world type
    # of the same name family.
    assert not same_rigid_family(
        db_session,
        **_kwargs(project),
        left_entity_type="campaign",
        right_entity_type="organization",
    )


# ---------------------------------------------------------------------------
# Review packagers: cross-type components (de-partitioned union-find)
# ---------------------------------------------------------------------------


def _review_candidate(
    entity_type_name: str,
    source_entity_id: uuid.UUID,
    candidate_entity_id: uuid.UUID,
) -> EntityResolutionCandidate:
    return EntityResolutionCandidate(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        contract_id=uuid.uuid4(),
        contract_version=1,
        entity_type_name=entity_type_name,
        pair_key=f"{source_entity_id}:{candidate_entity_id}",
        source_entity_id=source_entity_id,
        candidate_entity_id=candidate_entity_id,
        source_kind="learned_sample",
        score=0.5,
        action=RESOLUTION_CANDIDATE_REVIEW,
        explanation="review",
        evidence={},
    )


def test_default_contracts_skip_non_world_types(db_session: Session, project: Project) -> None:
    from backend.modules.ontology.identity_resolution.contracts import (
        ensure_default_resolution_contracts_for_project,
    )

    _seed_diocese_ontology(db_session, project)
    _entity(db_session, project, "parish", "Holy Spirit")
    _entity(db_session, project, "campaign", "Fall Appeal")  # operational, never resolves
    db_session.flush()

    contracts = ensure_default_resolution_contracts_for_project(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    typed = {contract.entity_type_name for contract in contracts}
    assert "parish" in typed
    assert "campaign" not in typed


def test_component_packages_form_one_cross_type_component() -> None:
    from backend.modules.ontology.identity_resolution.component_packages import (
        review_component_packages_from_candidates,
    )

    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    # Two review edges scoped to DIFFERENT types that share entity ``b``: the
    # de-partitioned union-find must collapse them into a single component so a
    # reviewer settles the whole cross-type neighbourhood at once.
    result = review_component_packages_from_candidates(
        [
            _review_candidate("parish", a, b),
            _review_candidate("organization", b, c),
        ]
    )
    assert len(result.packages) == 1
    assert set(result.packages[0]["canonical_entity_ids"]) == {str(a), str(b), str(c)}
