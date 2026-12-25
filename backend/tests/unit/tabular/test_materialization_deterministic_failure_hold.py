"""A mapping that fails on its configuration is not re-queued until that changes."""

import uuid
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import ProgrammingError
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError
from backend.modules.ontology.projection import async_runs
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.projection.materialization_deterministic_failure import (
    DETERMINISTIC_FAILURE_OPTION,
    DETERMINISTIC_HOLD_REPROBE,
    INVALID_IDENTITY_CONTRACT,
    UNAPPROVED_ACCESS_INPUT,
    UNAPPROVED_ACCESS_INPUT_MESSAGE,
    classify_deterministic_failure,
    deterministic_failure_message,
    deterministic_failure_option,
    refused_access_rule,
    release_unapproved_input_hold,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    MaterializationRefreshPaused,
)
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    refresh_stale_tabular_materializations,
)
from backend.tests.unit.tabular.test_async_materialization import _fixture
from backend.tests.unit.tabular.test_tabular_materialization_freshness import _seed_stale_mapping
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

pytestmark = pytest.mark.integration

AUTOMATIC_TRIGGERS = ["scheduled", "event", "asset_graph"]


def _failed_run(db_session: Session, project: Project, *, deterministic: bool):
    mapping, table = _fixture(db_session, project)
    args = dict(mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None)
    run = enqueue_materialization_run(db_session, **args, trigger_kind="event")
    run.status = "failed"
    run.error = "composite_key_config.keys cannot exceed 16"
    run.completed_at = utcnow()
    if deterministic:
        run.execution_options = {
            **run.execution_options,
            DETERMINISTIC_FAILURE_OPTION: deterministic_failure_option(INVALID_IDENTITY_CONTRACT),
        }
    db_session.add(run)
    db_session.commit()
    return mapping, args, run


def test_classification_names_only_configuration_failures() -> None:
    assert (
        classify_deterministic_failure(InvalidResolutionContractError("bad"))
        == INVALID_IDENTITY_CONTRACT
    )
    try:
        try:
            raise InvalidResolutionContractError("bad")
        except InvalidResolutionContractError as cause:
            raise RuntimeError("wrapped") from cause
    except RuntimeError as wrapped:
        assert classify_deterministic_failure(wrapped) == INVALID_IDENTITY_CONTRACT
    for transient in (
        RuntimeError("native materialization cannot reserve its minimum scratch capacity"),
        RuntimeError("Time-series cache input changed during materialization"),
        TimeoutError("statement timeout"),
        MemoryError(),
    ):
        assert classify_deterministic_failure(transient) is None


@pytest.mark.parametrize("trigger", AUTOMATIC_TRIGGERS)
def test_deterministic_failure_holds_automatic_enqueue_until_mapping_changes(
    db_session: Session, project: Project, trigger: str
) -> None:
    mapping, args, failed = _failed_run(db_session, project, deterministic=True)

    with pytest.raises(MaterializationRefreshPaused, match="invalid_identity_contract"):
        enqueue_materialization_run(db_session, **args, trigger_kind=trigger)
    db_session.rollback()

    # A new source transaction does not clear a configuration failure.
    table = args["datatable"]
    table.live_transaction_id = None
    table.row_count = 999
    db_session.add(table)
    db_session.commit()
    with pytest.raises(MaterializationRefreshPaused):
        enqueue_materialization_run(db_session, **args, trigger_kind=trigger)
    db_session.rollback()

    # Editing the mapping releases the hold.
    mapping.mapping_config = {**mapping.mapping_config, "name_column": "label"}
    db_session.add(mapping)
    db_session.commit()
    released = enqueue_materialization_run(db_session, **args, trigger_kind=trigger)
    assert released.id != failed.id
    assert released.status == "queued"


def test_schema_change_releases_the_hold(db_session: Session, project: Project) -> None:
    mapping, args, failed = _failed_run(db_session, project, deterministic=True)
    mapping.schema_fingerprint = "repinned"
    db_session.add(mapping)
    db_session.commit()
    assert enqueue_materialization_run(db_session, **args, trigger_kind="scheduled").id != failed.id


def test_manual_materialization_is_never_held(db_session: Session, project: Project) -> None:
    _mapping, args, failed = _failed_run(db_session, project, deterministic=True)
    manual = enqueue_materialization_run(db_session, **args)
    assert manual.id != failed.id
    assert manual.status == "queued"


def test_hold_reprobes_once_after_the_window(db_session: Session, project: Project) -> None:
    _mapping, args, failed = _failed_run(db_session, project, deterministic=True)
    failed.completed_at = utcnow() - DETERMINISTIC_HOLD_REPROBE - timedelta(minutes=1)
    db_session.add(failed)
    db_session.commit()
    assert enqueue_materialization_run(db_session, **args, trigger_kind="event").id != failed.id


@pytest.mark.parametrize("trigger", AUTOMATIC_TRIGGERS)
def test_transient_failure_is_still_retried(
    db_session: Session, project: Project, trigger: str
) -> None:
    _mapping, args, failed = _failed_run(db_session, project, deterministic=False)
    assert enqueue_materialization_run(db_session, **args, trigger_kind=trigger).id != failed.id


def test_hold_is_per_mapping(db_session: Session, project: Project) -> None:
    _failed_run(db_session, project, deterministic=True)
    other, other_table = _fixture(db_session, project)
    queued = enqueue_materialization_run(
        db_session,
        mapping=other,
        datatable=other_table,
        tenant_id=project.tenant_id,
        actor_id=None,
        trigger_kind="event",
    )
    assert queued.status == "queued"


def test_sweep_reports_held_mapping_without_dispatch(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Held")
    run = fixture["run"]
    mapping = fixture["mapping"]
    from backend.modules.ontology.projection.materialization_semantics import (
        MAPPING_CONTENT_FINGERPRINT_OPTION,
        mapping_content_fingerprint,
    )

    run.status = "failed"
    run.error = "composite_key_config.keys cannot exceed 16"
    run.execution_options = {
        **(run.execution_options or {}),
        MAPPING_CONTENT_FINGERPRINT_OPTION: mapping_content_fingerprint(mapping),
        DETERMINISTIC_FAILURE_OPTION: deterministic_failure_option(INVALID_IDENTITY_CONTRACT),
    }
    db_session.add(run)
    db_session.commit()
    dispatched: list[tuple] = []
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda *args: dispatched.append(args),
    )

    result = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)

    assert result["needs_operator_mappings"] == 1
    assert result["queued_mappings"] == 0
    assert result["failures"] == []
    assert dispatched == []


def test_asset_event_path_skips_a_held_mapping(db_session: Session, project: Project) -> None:
    from backend.modules.asset_graph.assets.tabular_ontology import (
        materialize_tabular_ontology,
    )

    mapping, _args, failed = _failed_run(db_session, project, deterministic=True)
    context = RunContext(
        session=db_session,
        upstream={},
        now=utcnow(),
        partition_key=str(mapping.id),
    )

    result = materialize_tabular_ontology(context=context)

    assert result["status"] == "skipped"
    assert result["reason"] == "automatic_refresh_held"
    assert result["mapping_id"] == str(mapping.id)
    assert failed.status == "failed"


def test_actor_stamps_a_configuration_failure_on_the_failed_run(
    db_session, session_factory, project, monkeypatch
) -> None:
    import backend.workers.runtime as runtime
    from backend.workers import tabular_materialization as worker

    run = _queued_run(db_session, project)

    def failing_work(**kwargs):
        raise InvalidResolutionContractError("composite_key_config.keys cannot exceed 16")

    @contextmanager
    def lease(**kwargs):
        yield None

    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(async_runs, "materialization_lease", lease)
    monkeypatch.setattr(worker, "execute_materialization_run", failing_work)
    with pytest.raises(InvalidResolutionContractError):
        worker.run_tabular_materialization_actor.fn(str(run.id))

    db_session.refresh(run)
    assert run.status == "failed"
    assert run.execution_options[DETERMINISTIC_FAILURE_OPTION]["kind"] == INVALID_IDENTITY_CONTRACT


def test_actor_does_not_stamp_a_transient_failure(
    db_session, session_factory, project, monkeypatch
) -> None:
    import backend.workers.runtime as runtime
    from backend.workers import tabular_materialization as worker

    run = _queued_run(db_session, project)

    def failing_work(**kwargs):
        raise RuntimeError("native materialization cannot reserve its minimum scratch capacity")

    @contextmanager
    def lease(**kwargs):
        yield None

    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(async_runs, "materialization_lease", lease)
    monkeypatch.setattr(worker, "execute_materialization_run", failing_work)
    with pytest.raises(RuntimeError):
        worker.run_tabular_materialization_actor.fn(str(run.id))

    db_session.refresh(run)
    assert run.status == "failed"
    assert DETERMINISTIC_FAILURE_OPTION not in run.execution_options


class _GuardRefusal(Exception):
    """A psycopg error as the access-input guard raises it (SQLSTATE 42501)."""

    def __init__(self, message: str, pgcode: str = "42501", detail: str | None = None) -> None:
        super().__init__(message)
        self.pgcode = pgcode
        self.diag = SimpleNamespace(message_detail=detail)


def _wrapped(original: Exception) -> Exception:
    return ProgrammingError("INSERT INTO entity_relationships ...", {}, original)


GUARD_TEXT = "Changing protected access inputs requires current authority or an approved source"


def test_access_input_refusal_is_a_configuration_failure() -> None:
    refused = _wrapped(_GuardRefusal(GUARD_TEXT))

    assert classify_deterministic_failure(refused) == UNAPPROVED_ACCESS_INPUT
    assert deterministic_failure_message(refused) == UNAPPROVED_ACCESS_INPUT_MESSAGE
    assert "INSERT" not in UNAPPROVED_ACCESS_INPUT_MESSAGE


def test_other_permission_errors_are_not_held() -> None:
    for other in (
        _wrapped(_GuardRefusal("permission denied for table entities")),
        _wrapped(_GuardRefusal(GUARD_TEXT, pgcode="40001")),
    ):
        assert classify_deterministic_failure(other) is None
        assert deterministic_failure_message(other) is None


def test_approving_the_mapping_releases_only_its_access_hold(
    db_session: Session, project: Project
) -> None:
    mapping, args, failed = _failed_run(db_session, project, deterministic=True)
    failed.execution_options = {
        **failed.execution_options,
        DETERMINISTIC_FAILURE_OPTION: deterministic_failure_option(UNAPPROVED_ACCESS_INPUT),
    }
    db_session.add(failed)
    db_session.commit()
    with pytest.raises(MaterializationRefreshPaused, match=UNAPPROVED_ACCESS_INPUT):
        enqueue_materialization_run(db_session, **args, trigger_kind="event")
    db_session.rollback()

    assert release_unapproved_input_hold(db_session, mapping.id) == 1
    db_session.commit()

    released = enqueue_materialization_run(db_session, **args, trigger_kind="event")
    assert released.id != failed.id
    assert released.status == "queued"


def test_approval_leaves_a_configuration_hold_in_place(
    db_session: Session, project: Project
) -> None:
    mapping, args, _failed = _failed_run(db_session, project, deterministic=True)

    assert release_unapproved_input_hold(db_session, mapping.id) == 0
    db_session.commit()
    with pytest.raises(MaterializationRefreshPaused, match=INVALID_IDENTITY_CONTRACT):
        enqueue_materialization_run(db_session, **args, trigger_kind="event")


def test_the_refusal_names_the_rule_that_refused_it() -> None:
    rule = uuid.uuid4()

    assert (
        refused_access_rule(_wrapped(_GuardRefusal(GUARD_TEXT, detail=f"access rule {rule}")))
        == rule
    )
    assert refused_access_rule(_wrapped(_GuardRefusal(GUARD_TEXT))) is None
    assert refused_access_rule(_wrapped(_GuardRefusal(GUARD_TEXT, detail="access rule x"))) is None
    other = _GuardRefusal("permission denied", detail=f"access rule {rule}")
    assert refused_access_rule(_wrapped(other)) is None


def test_actor_names_the_refusing_rule(db_session, session_factory, project, monkeypatch) -> None:
    import backend.workers.runtime as runtime
    from backend.workers import tabular_materialization as worker

    run = _queued_run(db_session, project)
    rule = uuid.uuid4()

    def refused_work(**kwargs):
        raise _wrapped(_GuardRefusal(GUARD_TEXT, detail=f"access rule {rule}"))

    @contextmanager
    def lease(**kwargs):
        yield None

    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(async_runs, "materialization_lease", lease)
    monkeypatch.setattr(worker, "execute_materialization_run", refused_work)
    with pytest.raises(ProgrammingError):
        worker.run_tabular_materialization_actor.fn(str(run.id))

    db_session.refresh(run)
    assert run.status == "failed"
    assert run.error == UNAPPROVED_ACCESS_INPUT_MESSAGE
    assert run.execution_options[DETERMINISTIC_FAILURE_OPTION]["kind"] == UNAPPROVED_ACCESS_INPUT
    assert run.execution_options[DETERMINISTIC_FAILURE_OPTION]["rule_id"] == str(rule)


def test_sweep_refreshes_a_mapping_an_approval_released_without_backing_off(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.modules.ontology.projection.materialization_semantics import (
        MAPPING_CONTENT_FINGERPRINT_OPTION,
        mapping_content_fingerprint,
    )

    fixture = _seed_stale_mapping(db_session, project, name="Invoices")
    run, mapping = fixture["run"], fixture["mapping"]
    run.status = "failed"
    run.error = UNAPPROVED_ACCESS_INPUT_MESSAGE
    run.execution_options = {
        **(run.execution_options or {}),
        MAPPING_CONTENT_FINGERPRINT_OPTION: mapping_content_fingerprint(mapping),
        DETERMINISTIC_FAILURE_OPTION: deterministic_failure_option(UNAPPROVED_ACCESS_INPUT),
    }
    db_session.add(run)
    db_session.commit()
    dispatched: list[tuple] = []
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda *args: dispatched.append(args),
    )
    held = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)
    assert held["needs_operator_mappings"] == 1

    # The approval releases the hold; the run failed minutes ago, inside the
    # failure backoff, and is refreshed on this sweep all the same.
    assert release_unapproved_input_hold(db_session, mapping.id) == 1
    db_session.commit()
    released = refresh_stale_tabular_materializations(db_session, project=project, actor_id=None)

    assert released["queued_mappings"] == 1
    assert len(dispatched) == 1
