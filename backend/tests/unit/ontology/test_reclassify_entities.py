"""Unit tests for the general, DAG-driven entity reclassification pass.

The pure matcher (:mod:`backend.modules.ontology.reclassify.matching`) is
exercised directly; the plan/apply/down machinery runs against the shared
per-test rolled-back Postgres session with a seeded parent + child subtypes.
Nothing domain-specific is baked in: subtypes, aliases, and the parent are all
seeded here from the operator side, exactly as a real project would define them.

The embedding tier is gated behind the ``TypeEmbeddingContext`` seam the
vocabulary layer uses, so it is mocked with a canned ``embed_texts`` closure and
never needs a live encoder.
"""

from __future__ import annotations

from pathlib import Path

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.reclassify import (
    KEY_RECLASSIFIED_BY,
    KEY_RECLASSIFIED_FROM,
    KEY_RECLASSIFIED_PARENT,
    KEY_RECLASSIFIED_SIGNAL,
    RECLASSIFY_MARKER,
    SubtypeCandidate,
    build_down_plan,
    build_forward_plan,
    classify_entity,
    gather_subtypes,
    reclassify,
)
from backend.modules.ontology.reclassify.matching import (
    OUTCOME_AMBIGUOUS,
    OUTCOME_CLASSIFIED,
    OUTCOME_STAYED,
    SIGNAL_ALIAS,
    SIGNAL_EMBEDDING,
    SIGNAL_EXACT,
)
from backend.modules.ontology.vocabulary_resolution.type_embeddings import (
    TypeEmbeddingContext,
)

PARENT = "organization"

# ---------------------------------------------------------------------------
# Pure matcher (no DB, no encoder)
# ---------------------------------------------------------------------------


def _sub(name: str, *, aliases: tuple[str, ...] = (), depth: int = 1, **kw) -> SubtypeCandidate:
    return SubtypeCandidate(name=name, aliases=aliases, depth=depth, **kw)


def test_exact_name_match_classifies_by_name() -> None:
    subtypes = [_sub("school"), _sub("clinic")]
    result = classify_entity("Holy Cross High School", subtypes)
    assert result.outcome == OUTCOME_CLASSIFIED
    assert result.subtype == "school"
    assert result.signal == SIGNAL_EXACT


def test_alias_match_classifies_by_alias() -> None:
    subtypes = [_sub("school", aliases=("academy", "prep")), _sub("clinic")]
    result = classify_entity("St. Aloysius Academy", subtypes)
    assert result.outcome == OUTCOME_CLASSIFIED
    assert result.subtype == "school"
    assert result.signal == SIGNAL_ALIAS


def test_multiword_alias_matches_only_as_contiguous_phrase() -> None:
    subtypes = [_sub("parish", aliases=("catholic church", "church"))]
    assert classify_entity("St. Peter Catholic Church", subtypes).subtype == "parish"
    # Whole-token: 'church' must not match inside 'Churchill'.
    assert classify_entity("Churchill Insurance Group", subtypes).outcome == OUTCOME_STAYED


def test_no_subtype_match_stays_parent() -> None:
    subtypes = [_sub("school", aliases=("academy",)), _sub("clinic")]
    result = classify_entity("Cascadia Outfitters", subtypes)
    assert result.outcome == OUTCOME_STAYED
    assert result.subtype is None


def test_name_exact_outranks_alias_exact_at_equal_depth() -> None:
    # 'school' matches subtype school by NAME; 'academy' matches subtype
    # institute by ALIAS. Same depth -> name beats alias, not ambiguous.
    subtypes = [_sub("school"), _sub("institute", aliases=("academy",))]
    result = classify_entity("Academy of the Sacred Heart School", subtypes)
    assert result.outcome == OUTCOME_CLASSIFIED
    assert result.subtype == "school"
    assert result.signal == SIGNAL_EXACT


def test_two_alias_tie_is_ambiguous_not_a_guess() -> None:
    # Both subtypes match by ALIAS at the same depth -> ambiguous, stay put.
    subtypes = [
        _sub("foundation", aliases=("alpha",)),
        _sub("fund", aliases=("beta",)),
    ]
    result = classify_entity("Alpha Beta Center", subtypes)
    assert result.outcome == OUTCOME_AMBIGUOUS
    assert result.subtype is None
    assert result.ambiguous_between == ("foundation", "fund")


def test_deeper_dag_node_beats_shallower() -> None:
    # organization -> school -> high_school. 'high school' matches both the
    # deep node (name) and the shallow one ('school'); deeper wins (most specific).
    subtypes = [
        _sub("school", depth=1),
        _sub("high_school", aliases=("high school",), depth=2),
    ]
    result = classify_entity("Lincoln High School", subtypes)
    assert result.outcome == OUTCOME_CLASSIFIED
    assert result.subtype == "high_school"


def test_embedding_tier_only_fires_when_no_exact_match() -> None:
    # No surface token overlaps 'firm'/'clinic'; the encoder places the entity
    # nearest the 'firm' rendering, clearing the 0.85 threshold.
    def embed_texts(texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            if "firm" in text:
                out.append([1.0, 0.0])
            elif "clinic" in text:
                out.append([0.0, 1.0])
            else:  # the raw entity surface
                out.append([1.0, 0.0])
        return out

    context = TypeEmbeddingContext(embed_texts=embed_texts, entity_threshold=0.85)
    subtypes = [_sub("firm"), _sub("clinic")]
    result = classify_entity("Peaceful Meadows", subtypes, embedding=context)
    assert result.outcome == OUTCOME_CLASSIFIED
    assert result.signal == SIGNAL_EMBEDDING
    assert result.subtype == "firm"


def test_embedding_below_threshold_stays_parent() -> None:
    def embed_texts(texts: list[str]) -> list[list[float]]:
        # Orthogonal -> cosine 0, never clears the 0.85 gate.
        return [[1.0, 0.0] if i == 0 else [0.0, 1.0] for i, _ in enumerate(texts)]

    context = TypeEmbeddingContext(embed_texts=embed_texts, entity_threshold=0.85)
    result = classify_entity("Nothing Alike", [_sub("firm")], embedding=context)
    assert result.outcome == OUTCOME_STAYED


def test_empty_candidate_set_stays_parent() -> None:
    assert classify_entity("Anything At All", []).outcome == OUTCOME_STAYED


# ---------------------------------------------------------------------------
# DB-backed gather / plan / apply / down
# ---------------------------------------------------------------------------


def _def(
    session: Session, project: Project, name: str, *, parent_type: str = PARENT, **kw
) -> EntityTypeDefinition:
    row = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        parent_type=parent_type,
        **kw,
    )
    session.add(row)
    return row


def _entity(
    session: Session,
    project: Project,
    name: str,
    *,
    entity_type: str = PARENT,
    properties: dict | None = None,
) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties=properties or {},
    )
    session.add(row)
    return row


def _seed_org_subtypes(session: Session, project: Project) -> None:
    _def(session, project, "school", type_aliases=["academy", "prep"])
    _def(session, project, "clinic", type_aliases=["hospital", "medical center"])
    _def(session, project, "parish", type_aliases=["catholic church", "church"])
    session.flush()


def _entities_by_name(session: Session, project: Project) -> dict[str, Entity]:
    stmt = select(Entity).where(col(Entity.project_id) == project.id)
    return {row.canonical_name: row for row in session.scalars(stmt)}


def test_gather_subtypes_walks_the_dag_with_depth(
    db_session: Session, project: Project
) -> None:
    from backend.models.base import utcnow

    _def(db_session, project, "school", type_aliases=["academy"])
    _def(db_session, project, "high_school", parent_type="school", type_aliases=["high school"])
    _def(db_session, project, "retired", deprecated_at=utcnow())
    db_session.flush()

    live, deprecated = gather_subtypes(db_session, project, PARENT)
    depth_by_name = {c.name: c.depth for c in live}
    assert depth_by_name == {"school": 1, "high_school": 2}
    assert [c.name for c in deprecated] == ["retired"]


def test_forward_plan_buckets_and_writes_nothing(
    db_session: Session, project: Project
) -> None:
    _seed_org_subtypes(db_session, project)
    _entity(db_session, project, "Holy Cross High School")  # name -> school
    _entity(db_session, project, "St. Aloysius Academy")  # alias -> school
    _entity(db_session, project, "St. Mary Catholic Church")  # alias -> parish
    _entity(db_session, project, "Cascadia Outfitters")  # no signal -> stays org
    _entity(db_session, project, "Downtown Clinic", entity_type="clinic")  # already correct
    _entity(db_session, project, "Riverside Medical Center", entity_type="parish")  # mistyped

    plan = build_forward_plan(db_session, project, PARENT)
    to_types = {c.name: (c.to_type, c.signal) for c in plan.changes}

    assert to_types == {
        "Holy Cross High School": ("school", SIGNAL_EXACT),
        "St. Aloysius Academy": ("school", SIGNAL_ALIAS),
        "St. Mary Catholic Church": ("parish", SIGNAL_ALIAS),
        "Riverside Medical Center": ("clinic", SIGNAL_ALIAS),  # parish re-checked + fixed
    }
    assert plan.stayed.get(PARENT) == 1  # Cascadia Outfitters
    assert plan.already_correct == 1  # Downtown Clinic
    assert plan.scanned == {PARENT: 4, "clinic": 1, "parish": 1}

    # Dry run wrote nothing.
    entities = _entities_by_name(db_session, project)
    assert entities["Holy Cross High School"].entity_type == PARENT
    assert entities["Riverside Medical Center"].entity_type == "parish"


def test_ambiguous_two_alias_tie_stays_and_is_flagged(
    db_session: Session, project: Project
) -> None:
    _def(db_session, project, "foundation", type_aliases=["alpha"])
    _def(db_session, project, "fund", type_aliases=["beta"])
    db_session.flush()
    _entity(db_session, project, "Alpha Beta Center")

    plan = build_forward_plan(db_session, project, PARENT)
    assert plan.changes == []
    assert len(plan.ambiguous) == 1
    amb = plan.ambiguous[0]
    assert amb.name == "Alpha Beta Center"
    assert amb.between == ("foundation", "fund")
    # Still the parent afterwards (a dry run never writes).
    assert _entities_by_name(db_session, project)["Alpha Beta Center"].entity_type == PARENT


def test_deprecated_subtype_is_skipped_not_crashed(
    db_session: Session, project: Project
) -> None:
    from backend.models.base import utcnow

    _def(db_session, project, "school", type_aliases=["academy"])
    _def(db_session, project, "parish", type_aliases=["church"], deprecated_at=utcnow())
    db_session.flush()
    _entity(db_session, project, "St. Aloysius Academy")  # live -> school
    _entity(db_session, project, "St. Mary Church")  # only deprecated parish

    plan = build_forward_plan(db_session, project, PARENT)
    assert {c.name for c in plan.changes} == {"St. Aloysius Academy"}
    assert len(plan.skips) == 1
    skip = plan.skips[0]
    assert skip.name == "St. Mary Church"
    assert skip.would_be_type == "parish"
    assert "deprecated" in skip.reason
    assert plan.deprecated_subtypes == ["parish"]


def test_parent_with_no_live_children_is_a_no_op(
    db_session: Session, project: Project
) -> None:
    # No subtypes defined at all: nothing to classify into, never crashes.
    _entity(db_session, project, "Holy Cross High School")
    plan = build_forward_plan(db_session, project, PARENT)
    assert plan.changes == []
    assert plan.skips == []
    assert plan.stayed.get(PARENT) == 1


def test_apply_stamps_provenance_and_is_idempotent(
    db_session: Session, project: Project
) -> None:
    _seed_org_subtypes(db_session, project)
    _entity(db_session, project, "St. Aloysius Academy")
    _entity(db_session, project, "St. Mary Catholic Church")

    reclassify(db_session, project, PARENT, apply=True)
    db_session.flush()

    entities = _entities_by_name(db_session, project)
    academy = entities["St. Aloysius Academy"]
    assert academy.entity_type == "school"
    assert academy.properties[KEY_RECLASSIFIED_BY] == RECLASSIFY_MARKER
    assert academy.properties[KEY_RECLASSIFIED_FROM] == PARENT
    assert academy.properties[KEY_RECLASSIFIED_SIGNAL] == SIGNAL_ALIAS
    assert academy.properties[KEY_RECLASSIFIED_PARENT] == PARENT
    assert entities["St. Mary Catholic Church"].entity_type == "parish"

    # Re-running forward is a no-op: reclassified rows re-classify to themselves.
    second = build_forward_plan(db_session, project, PARENT)
    assert second.changes == []


def test_down_reverts_only_stamped_rows(
    db_session: Session, project: Project
) -> None:
    _seed_org_subtypes(db_session, project)
    _entity(db_session, project, "St. Aloysius Academy")
    # A pre-existing school NOT stamped by this pass must never be touched.
    _entity(db_session, project, "Untouched Prep", entity_type="school")

    reclassify(db_session, project, PARENT, apply=True)
    db_session.flush()
    reclassify(db_session, project, PARENT, down=True, apply=True)
    db_session.flush()

    entities = _entities_by_name(db_session, project)
    reverted = entities["St. Aloysius Academy"]
    assert reverted.entity_type == PARENT
    assert KEY_RECLASSIFIED_BY not in reverted.properties
    assert KEY_RECLASSIFIED_FROM not in reverted.properties
    # The unstamped school is left exactly as it was.
    assert entities["Untouched Prep"].entity_type == "school"

    # Re-running down is a no-op.
    assert build_down_plan(db_session, project, PARENT).changes == []


def test_down_is_scoped_to_its_parent(db_session: Session, project: Project) -> None:
    # Two parents; reverting one leaves the other's stamped rows untouched.
    _def(db_session, project, "school", type_aliases=["academy"])
    _def(db_session, project, "physician", parent_type="person", type_aliases=["doctor"])
    db_session.flush()
    _entity(db_session, project, "St. Aloysius Academy")
    _entity(db_session, project, "Dr. Alice Doctor", entity_type="person")

    reclassify(db_session, project, PARENT, apply=True)
    reclassify(db_session, project, "person", apply=True)
    db_session.flush()

    # Revert only the organization parent.
    reclassify(db_session, project, PARENT, down=True, apply=True)
    db_session.flush()

    entities = _entities_by_name(db_session, project)
    assert entities["St. Aloysius Academy"].entity_type == PARENT  # reverted
    assert entities["Dr. Alice Doctor"].entity_type == "physician"  # untouched


def test_report_matches_applied_changes(
    db_session: Session, project: Project
) -> None:
    _seed_org_subtypes(db_session, project)
    _entity(db_session, project, "St. Aloysius Academy")
    _entity(db_session, project, "Holy Cross High School")
    _entity(db_session, project, "Cascadia Outfitters")  # stays

    plan = reclassify(db_session, project, PARENT, apply=True)
    db_session.flush()
    report = plan.report()

    reported = {(c["name"], c["from_type"], c["to_type"], c["signal"]) for c in report["changes"]}
    assert reported == {
        ("St. Aloysius Academy", PARENT, "school", SIGNAL_ALIAS),
        ("Holy Cross High School", PARENT, "school", SIGNAL_EXACT),
    }
    assert report["change_count"] == 2
    assert report["classified_counts"]["school"] == 2
    assert report["classified_counts_by_signal"] == {SIGNAL_ALIAS: 1, SIGNAL_EXACT: 1}
    assert report["applied"] is True

    # The DB reflects precisely those changes.
    entities = _entities_by_name(db_session, project)
    applied = {
        (name, e.entity_type)
        for name, e in entities.items()
        if e.properties.get(KEY_RECLASSIFIED_BY) == RECLASSIFY_MARKER
    }
    assert applied == {
        ("St. Aloysius Academy", "school"),
        ("Holy Cross High School", "school"),
    }


def test_embedding_tier_composes_through_the_service(
    db_session: Session, project: Project
) -> None:
    # An entity with no surface overlap resolves semantically through the same
    # TypeEmbeddingContext seam the vocabulary layer uses.
    _def(db_session, project, "firm", description="a professional services company")
    _def(db_session, project, "clinic", description="a medical care facility")
    db_session.flush()
    _entity(db_session, project, "Wolfram and Hart")

    def embed_texts(texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            if text == "Wolfram and Hart":
                out.append([1.0, 0.0])
            elif "firm" in text or "professional services" in text:
                out.append([0.99, 0.10])
            else:
                out.append([0.0, 1.0])
        return out

    context = TypeEmbeddingContext(embed_texts=embed_texts, entity_threshold=0.85)
    plan = build_forward_plan(db_session, project, PARENT, embedding=context)
    assert {(c.name, c.to_type, c.signal) for c in plan.changes} == {
        ("Wolfram and Hart", "firm", SIGNAL_EMBEDDING)
    }


def test_module_is_domain_literal_free() -> None:
    # The whole point: no diocese/parish/school hardcoding lives in the module.
    root = Path(__file__).resolve().parents[4] / "backend" / "modules" / "ontology" / "reclassify"
    banned = ("parish", "diocese", "school", "academy", "ministry", "church")
    for path in root.glob("*.py"):
        source = path.read_text().lower()
        for word in banned:
            assert word not in source, f"domain literal {word!r} leaked into {path.name}"
