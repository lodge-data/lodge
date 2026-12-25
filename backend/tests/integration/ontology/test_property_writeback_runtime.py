"""The property writer against the database: matching, typing, and the
typed rows and definitions it leaves behind."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.property_writeback_runtime as runtime
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles import ownership
from backend.modules.ontology.entity_profiles.service import update_entity_profile_overrides
from backend.modules.ontology.source_writeback import scope

pytestmark = pytest.mark.integration


def _state(db_session: Session, project: Project, name: str, **props: object) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="state",
        canonical_name=name,
        properties=dict(props),
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def _typed_number(db_session: Session, entity_id: uuid.UUID, name: str) -> float | None:
    row = db_session.exec(
        select(OntologyPropertyValue)
        .where(col(OntologyPropertyValue.entity_id) == entity_id)
        .where(col(OntologyPropertyValue.property_name) == name)
    ).first()
    return None if row is None else row.value_number


def _producer() -> runtime.WritebackProducer:
    return runtime.WritebackProducer(
        definition_id=uuid.uuid4(), run_id=uuid.uuid4(), node_key="write_score", actor_id=None
    )


def _settings(**overrides: str) -> runtime.PropertyWritebackSettings:
    base = {
        "entity_type": "state",
        "property_name": "risk_score",
        "value_field": "score",
        "match_by": "name",
        "match_field": "name",
    }
    base.update(overrides)
    return runtime.PropertyWritebackSettings(**base)


def test_values_land_on_named_entities_and_define_the_property(
    db_session: Session, project: Project
) -> None:
    illinois = _state(db_session, project, "Illinois", lat=40.0)
    ohio = _state(db_session, project, "Ohio")
    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[
            {"name": "illinois", "score": "12"},
            {"name": "Ohio", "score": 74},
            {"name": "Nowhere", "score": 1},
            {"name": "Ohio", "score": ""},
        ],
        producer=_producer(),
    )
    db_session.commit()

    assert (result.written, result.unmatched, result.skipped, result.row_errors) == (2, 1, 1, 0)
    assert result.entities_touched == 2
    assert [row[runtime.OUTCOME_COLUMN] for row in result.rows] == [
        "written",
        "written",
        "unmatched",
        "skipped",
    ]

    db_session.refresh(illinois)
    db_session.refresh(ohio)
    # The numeric string was stored as a number, and existing properties
    # survived the write.
    assert illinois.properties == {"lat": 40.0, "risk_score": 12.0}
    assert ohio.properties == {"risk_score": 74}
    assert _typed_number(db_session, illinois.id, "risk_score") == 12.0
    assert _typed_number(db_session, ohio.id, "risk_score") == 74.0

    definition = db_session.exec(
        select(OntologyPropertyDefinition)
        .where(col(OntologyPropertyDefinition.project_id) == project.id)
        .where(col(OntologyPropertyDefinition.name) == "risk_score")
    ).one()
    assert definition.value_type == "number"


def test_a_run_leaves_a_hand_edited_value_and_says_so(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    illinois = _state(db_session, project, "Illinois", risk_score=10)
    ohio = _state(db_session, project, "Ohio", risk_score=10)
    update_entity_profile_overrides(
        db_session, illinois, authority="system", actor_id=None, properties={"risk_score": 55}
    )
    db_session.commit()
    sent: list[tuple[str, dict[str, object]]] = []

    def note(_session: Session, entity: Entity, values: dict[str, object], **_: object) -> list:
        if values:
            sent.append((entity.canonical_name, values))
        return []

    monkeypatch.setattr(runtime, "note_source_edit", note)
    monkeypatch.setattr(scope, "note_source_edit", note)

    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Illinois", "score": 12}, {"name": "Ohio", "score": 12}],
        producer=_producer(),
    )
    db_session.commit()

    assert (result.written, result.not_applied) == (1, 1)
    assert [row[runtime.OUTCOME_COLUMN] for row in result.rows] == ["not_applied", "written"]
    db_session.refresh(illinois)
    db_session.refresh(ohio)
    assert (illinois.properties["risk_score"], ohio.properties["risk_score"]) == (55, 12)
    assert sent == [("Ohio", {"risk_score": 12})]


def test_a_run_updates_the_layer_of_a_value_an_operation_wrote(
    db_session: Session, project: Project
) -> None:
    illinois = _state(db_session, project, "Illinois")
    ownership.apply_action_writeback(
        db_session,
        illinois,
        properties={"risk_score": 10},
        authority="system",
        actor_id=None,
        operation_run_id=uuid.uuid4(),
    )
    db_session.commit()

    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Illinois", "score": 12}],
        producer=_producer(),
    )
    ownership.reapply_ownership_overlay(db_session, [illinois])
    db_session.commit()

    assert result.written == 1
    db_session.refresh(illinois)
    assert illinois.properties["risk_score"] == 12


def test_two_entities_behind_one_name_are_refused_not_guessed(
    db_session: Session, project: Project
) -> None:
    first = _state(db_session, project, "Ohio")
    second = _state(db_session, project, "ohio")
    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "OHIO", "score": 5}],
        producer=_producer(),
    )
    db_session.commit()
    db_session.refresh(first)
    db_session.refresh(second)
    assert (result.written, result.ambiguous, result.entities_touched) == (0, 1, 0)
    assert result.rows[0][runtime.OUTCOME_COLUMN] == "ambiguous"
    assert first.properties == {} and second.properties == {}


def test_another_tenants_entity_is_invisible(db_session: Session, project: Project) -> None:
    foreign = Entity(
        tenant_id=uuid.uuid4(),
        project_id=project.id,
        entity_type="state",
        canonical_name="Ohio",
    )
    db_session.add(foreign)
    db_session.commit()
    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Ohio", "score": 5}],
        producer=_producer(),
    )
    db_session.commit()
    db_session.refresh(foreign)
    assert result.rows[0][runtime.OUTCOME_COLUMN] == "unmatched"
    assert foreign.properties == {}


def test_a_run_with_no_values_defines_nothing(db_session: Session, project: Project) -> None:
    ohio = _state(db_session, project, "Ohio")
    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Ohio", "score": None}, {"name": "Ohio"}],
        producer=_producer(),
    )
    db_session.commit()
    db_session.refresh(ohio)
    assert (result.written, result.skipped, result.entities_touched) == (0, 2, 0)
    assert ohio.properties == {}
    assert (
        db_session.exec(
            select(OntologyPropertyDefinition)
            .where(col(OntologyPropertyDefinition.project_id) == project.id)
            .where(col(OntologyPropertyDefinition.name) == "risk_score")
        ).first()
        is None
    )


def test_a_number_property_refuses_a_word_and_reports_the_row(
    db_session: Session, project: Project
) -> None:
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="risk_score",
            value_type="number",
        )
    )
    db_session.commit()
    illinois = _state(db_session, project, "Illinois")
    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Illinois", "score": "high"}, {"name": "Illinois", "score": 12}],
        producer=_producer(),
    )
    db_session.commit()
    db_session.refresh(illinois)
    assert (result.written, result.row_errors) == (1, 1)
    assert result.rows[0][runtime.OUTCOME_COLUMN] == "error"
    assert result.rows[0][runtime.ERROR_COLUMN] == "'high' is not a number"
    assert len(result.error_samples) == 1
    assert illinois.properties == {"risk_score": 12}


def test_an_existing_definition_decides_the_type(db_session: Session, project: Project) -> None:
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="tier",
            value_type="string",
        )
    )
    db_session.commit()
    ohio = _state(db_session, project, "Ohio")
    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(property_name="tier", value_field="tier"),
        rows=[{"name": "Ohio", "tier": " 3 "}],
        producer=_producer(),
    )
    db_session.commit()
    db_session.refresh(ohio)
    assert result.written == 1
    assert ohio.properties == {"tier": "3"}


def test_matching_by_id_ignores_other_types_and_archived_rows(
    db_session: Session, project: Project
) -> None:
    ohio = _state(db_session, project, "Ohio")
    city = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="city",
        canonical_name="Columbus",
    )
    db_session.add(city)
    db_session.commit()
    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(match_by="entity_id", match_field="id"),
        rows=[
            {"id": str(ohio.id), "score": 5},
            {"id": str(city.id), "score": 6},
            {"id": "not-a-uuid", "score": 7},
        ],
        producer=_producer(),
    )
    db_session.commit()
    db_session.refresh(city)
    assert [row[runtime.OUTCOME_COLUMN] for row in result.rows] == [
        "written",
        "unmatched",
        "unmatched",
    ]
    assert city.properties == {}


def test_matching_by_indexed_property_is_exact_and_unambiguous(
    db_session: Session, project: Project
) -> None:
    first = _state(db_session, project, "First", season_stint_id="Season:WI:2025:17:4")
    second = _state(db_session, project, "Second", season_stint_id="2025:18:9")
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="season_stint_id",
            value_type="string",
        )
    )
    db_session.commit()
    definitions = runtime.property_definitions_for_project(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    runtime.sync_entity_property_values(db_session, first, definitions_by_name=definitions)
    runtime.sync_entity_property_values(db_session, second, definitions_by_name=definitions)
    db_session.commit()

    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(
            match_by="property",
            match_field="season_stint_id",
            match_property="season_stint_id",
        ),
        rows=[
            {"season_stint_id": "Season:WI:2025:17:4", "score": 0.77},
            {"season_stint_id": "2025:missing", "score": 0.11},
        ],
        producer=_producer(),
    )
    db_session.commit()

    db_session.refresh(first)
    db_session.refresh(second)
    assert (result.written, result.unmatched, result.entities_touched) == (1, 1, 1)
    assert first.properties["risk_score"] == 0.77
    assert "risk_score" not in second.properties


def test_two_entities_behind_one_identity_property_are_refused(
    db_session: Session, project: Project
) -> None:
    first = _state(db_session, project, "First", external_key="duplicate")
    second = _state(db_session, project, "Second", external_key="duplicate")
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="external_key",
            value_type="string",
        )
    )
    db_session.commit()
    definitions = runtime.property_definitions_for_project(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    runtime.sync_entity_property_values(db_session, first, definitions_by_name=definitions)
    runtime.sync_entity_property_values(db_session, second, definitions_by_name=definitions)
    db_session.commit()

    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(
            match_by="property",
            match_field="external_key",
            match_property="external_key",
        ),
        rows=[{"external_key": "duplicate", "score": 0.77}],
        producer=_producer(),
    )
    db_session.commit()

    db_session.refresh(first)
    db_session.refresh(second)
    assert (result.written, result.ambiguous, result.entities_touched) == (0, 1, 0)
    assert "risk_score" not in first.properties
    assert "risk_score" not in second.properties


@pytest.fixture
def recompute_requests(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []
    monkeypatch.setattr(
        runtime,
        "enqueue_network_projection_recompute",
        lambda session, **kwargs: calls.append(kwargs),
    )
    return calls


def _provenance_count(db_session: Session, entity_id: uuid.UUID) -> int:
    return db_session.exec(
        select(func.count())
        .select_from(OntologyPropertyProvenance)
        .where(col(OntologyPropertyProvenance.entity_id) == entity_id)
        .where(col(OntologyPropertyProvenance.property_name) == "risk_score")
    ).one()


def test_rewriting_held_values_writes_nothing_and_requests_no_recompute(
    db_session: Session, project: Project, recompute_requests: list[dict]
) -> None:
    from backend.core.network.projections.signature import network_graph_signature

    ohio = _state(db_session, project, "Ohio")
    iowa = _state(db_session, project, "Iowa")
    rows = [{"name": "Ohio", "score": 74}, {"name": "Iowa", "score": "31"}]
    first = runtime.write_property_values(
        db_session, project=project, settings=_settings(), rows=rows, producer=_producer()
    )
    db_session.commit()
    assert (first.written, first.unchanged, first.entities_touched) == (2, 0, 2)
    assert len(recompute_requests) == 1
    db_session.refresh(ohio)
    db_session.refresh(iowa)
    ohio_updated, iowa_updated = ohio.updated_at, iowa.updated_at
    signature = network_graph_signature(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )

    # 74 again, and "31.0" is the number 31 Iowa already holds.
    again = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Ohio", "score": 74}, {"name": "Iowa", "score": "31.0"}],
        producer=_producer(),
    )
    db_session.commit()
    assert (again.written, again.unchanged, again.entities_touched) == (0, 2, 0)
    assert [row[runtime.OUTCOME_COLUMN] for row in again.rows] == ["unchanged", "unchanged"]
    assert [row[runtime.ENTITY_ID_COLUMN] for row in again.rows] == [str(ohio.id), str(iowa.id)]
    assert len(recompute_requests) == 1
    db_session.refresh(ohio)
    db_session.refresh(iowa)
    assert (ohio.updated_at, iowa.updated_at) == (ohio_updated, iowa_updated)
    assert ohio.properties == {"risk_score": 74} and iowa.properties == {"risk_score": 31.0}
    # The re-run still confirms each value for computed-value staleness, and
    # its provenance run is invisible to the graph fingerprint.
    assert _provenance_count(db_session, ohio.id) == 2
    assert (
        db_session.exec(
            select(func.count())
            .select_from(OntologyProjectionRun)
            .where(col(OntologyProjectionRun.project_id) == project.id)
            .where(col(OntologyProjectionRun.projector_id) == "property_writeback:write_score")
        ).one()
        == 2
    )
    assert (
        network_graph_signature(db_session, project_id=project.id, tenant_id=project.tenant_id)
        == signature
    )


def test_one_changed_value_is_written_beside_unchanged_ones(
    db_session: Session, project: Project, recompute_requests: list[dict]
) -> None:
    ohio = _state(db_session, project, "Ohio", risk_score=74)
    iowa = _state(db_session, project, "Iowa", risk_score=31)
    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Ohio", "score": 74}, {"name": "Iowa", "score": 33}],
        producer=_producer(),
    )
    db_session.commit()
    assert (result.written, result.unchanged, result.entities_touched) == (1, 1, 1)
    assert len(recompute_requests) == 1
    db_session.refresh(ohio)
    db_session.refresh(iowa)
    assert ohio.properties == {"risk_score": 74}
    assert iowa.properties == {"risk_score": 33}
    assert _typed_number(db_session, iowa.id, "risk_score") == 33.0


@pytest.mark.parametrize(
    ("stored", "raw", "expected"),
    [(1, True, True), ("12", 12, 12), (False, 0, 0)],
    ids=["number_to_bool", "text_to_number", "bool_to_number"],
)
def test_a_value_of_another_json_type_is_a_real_change(
    db_session: Session,
    project: Project,
    recompute_requests: list[dict],
    stored: object,
    raw: object,
    expected: object,
) -> None:
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="risk_score",
            value_type="string",
        )
    )
    ohio = _state(db_session, project, "Ohio", risk_score=stored)
    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Ohio", "score": raw}],
        producer=_producer(),
    )
    db_session.commit()
    assert (result.written, result.unchanged) == (1, 0)
    assert len(recompute_requests) == 1
    db_session.expire_all()
    value = db_session.get(Entity, ohio.id).properties["risk_score"]
    assert value == expected and type(value) is type(expected)


def test_an_unchanged_value_on_a_branch_makes_no_working_copy(
    db_session: Session, project: Project, recompute_requests: list[dict]
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope

    ohio = _state(db_session, project, "Ohio", risk_score=74)
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="What if")
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        result = runtime.write_property_values(
            db_session,
            project=project,
            settings=_settings(),
            rows=[{"name": "Ohio", "score": 74}],
            producer=_producer(),
        )
        db_session.commit()
    assert (result.written, result.unchanged, result.entities_touched) == (0, 1, 0)
    assert result.rows[0][runtime.ENTITY_ID_COLUMN] == str(ohio.id)
    assert recompute_requests == []
    assert (
        db_session.exec(
            select(func.count())
            .select_from(ProjectBranchChange)
            .where(col(ProjectBranchChange.branch_id) == branch.id)
        ).one()
        == 0
    )


def test_a_held_value_missing_its_typed_row_is_repaired(
    db_session: Session, project: Project, recompute_requests: list[dict]
) -> None:
    ohio = _state(db_session, project, "Ohio")
    runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Ohio", "score": 74}],
        producer=_producer(),
    )
    db_session.commit()
    typed = db_session.exec(
        select(OntologyPropertyValue)
        .where(col(OntologyPropertyValue.entity_id) == ohio.id)
        .where(col(OntologyPropertyValue.property_name) == "risk_score")
    ).one()
    db_session.delete(typed)
    db_session.commit()
    requests = len(recompute_requests)

    result = runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Ohio", "score": 74}],
        producer=_producer(),
    )
    db_session.commit()
    assert (result.written, result.unchanged) == (0, 1)
    assert _typed_number(db_session, ohio.id, "risk_score") == 74.0
    # The repaired typed row is a graph input, so the graph is asked to rebuild.
    assert len(recompute_requests) == requests + 1


def test_a_confirmed_value_leaves_the_entity_profile_current(
    db_session: Session,
    project: Project,
    recompute_requests: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.core.ontology.provenance.properties as provenance

    invalidated: list[uuid.UUID] = []
    monkeypatch.setattr(
        provenance,
        "_invalidate_entity_profile",
        lambda _session, *, entity_id, **_kwargs: invalidated.append(entity_id),
    )
    ohio = _state(db_session, project, "Ohio", risk_score=74)
    iowa = _state(db_session, project, "Iowa", risk_score=31)
    runtime.write_property_values(
        db_session,
        project=project,
        settings=_settings(),
        rows=[{"name": "Ohio", "score": 74}, {"name": "Iowa", "score": 33}],
        producer=_producer(),
    )
    db_session.commit()
    assert invalidated == [iowa.id]
    assert _provenance_count(db_session, ohio.id) == 1
