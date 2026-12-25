"""PostgreSQL-backed coverage for native relationship source endpoints."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pyarrow as pa
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.materialization import native_source_dimension
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.tests.integration.misc.native_source_dimension_support import (
    contribution as _contribution,
)
from backend.tests.integration.misc.native_source_dimension_support import (
    entity as _entity,
)
from backend.tests.integration.misc.native_source_dimension_support import (
    load as _load,
)
from backend.tests.integration.misc.native_source_dimension_support import (
    project_fixture,
    session_fixture,
)
from backend.tests.integration.misc.native_source_dimension_support import (
    scope as _scope,
)
from backend.tests.integration.misc.native_source_dimension_support import (
    scratch_row as _scratch_row,
)
from backend.tests.integration.misc.native_source_dimension_support import (
    source as _source,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def db_session() -> Iterator[Session]:
    yield from session_fixture()


@pytest.fixture
def project() -> SimpleNamespace:
    return project_fixture()


def test_current_checkpoint_uses_exact_mixed_type_scratch_identity(
    db_session: Session, project: SimpleNamespace
) -> None:
    identity = {
        "number": 7,
        "text": "007",
        "flag": True,
        "ratio": 1.5,
        "nullable": None,
    }
    columns = list(identity)
    datatable, mapping, _run, scratch = _scope(db_session, project)
    entity = _entity(db_session, project, "mixed")
    _scratch_row(
        scratch,
        ordinal=0,
        row_key="mixed-row",
        entity_id=entity.id,
        contribution_id=uuid.uuid4(),
        identity_filter=identity,
    )
    wrong_tenant = _entity(db_session, project, "wrong-tenant", tenant_id=None)
    _scratch_row(
        scratch,
        ordinal=1,
        row_key="wrong-tenant-row",
        entity_id=wrong_tenant.id,
        contribution_id=uuid.uuid4(),
        identity_filter=identity,
    )
    db_session.commit()
    timings: dict[str, float] = {}
    source = _source(pa.table({key: [value] for key, value in identity.items()}), timings)

    params = native_source_dimension._scope_params(
        scratch,
        mapping,
        SimpleNamespace(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=None,
        ),
    )
    plan = db_session.execute(
        text(
            "EXPLAIN (FORMAT JSON) "
            + native_source_dimension._scratch_identity_sql(deduped_entity_source=True)
        ),
        params,
    ).scalar_one()
    encoded_plan = str(plan)
    assert "entity_tabular_contributions" not in encoded_plan
    assert "'Node Type': 'Unique'" not in encoded_plan
    assert "'Node Type': 'Sort'" not in encoded_plan

    count, rows = _load(
        source,
        scratch=scratch,
        mapping=mapping,
        project=project,
        identity_columns=columns,
    )

    assert count == 1
    assert rows == [(7, "007", True, 1.5, None, "mixed-row", str(entity.id))]
    assert "runtime.relationship_source_dimension_scratch_fastpath" in timings
    assert "runtime.relationship_source_dimension_legacy_fallback" not in timings
    assert mapping.datatable_id == datatable.id


@pytest.mark.parametrize(
    "scope_column", ["project_id", "tenant_id", "project_branch_id", "mapping_id", "datatable_id"]
)
def test_fast_path_rejects_cross_project_run_scope(
    db_session: Session, project: SimpleNamespace, scope_column: str
) -> None:
    _datatable, mapping, run, scratch = _scope(db_session, project)
    entity = _entity(db_session, project, "scoped-game")
    _scratch_row(
        scratch,
        ordinal=0,
        row_key="scoped-row",
        entity_id=entity.id,
        contribution_id=uuid.uuid4(),
        identity_filter={"gameid": 9},
    )
    db_session.execute(
        text(
            f"UPDATE tabular_ontology_materialization_runs SET {scope_column} = :project_id "
            "WHERE id = :run_id"
        ),
        {"project_id": uuid.uuid4(), "run_id": run.id},
    )
    db_session.commit()
    source = _source(pa.table({"gameid": pa.array([9], type=pa.int64())}), {})

    count, rows = _load(
        source,
        scratch=scratch,
        mapping=mapping,
        project=project,
        identity_columns=["gameid"],
    )

    assert count == 0
    assert rows == []


@pytest.mark.parametrize(
    "scratch_identity",
    [None, {}, ["not-an-object"], {"gameid": "not-an-integer"}],
)
def test_old_or_malformed_checkpoint_falls_back_without_silent_loss(
    db_session: Session,
    project: SimpleNamespace,
    scratch_identity: Any,
) -> None:
    datatable, mapping, _run, scratch = _scope(db_session, project)
    entity = _entity(db_session, project, "game")
    contribution_id = uuid.uuid4()
    _contribution(
        db_session,
        project,
        datatable=datatable,
        mapping=mapping,
        contribution_id=contribution_id,
        identity_values={"gameid": 42},
    )
    _scratch_row(
        scratch,
        ordinal=0,
        row_key="game-row",
        entity_id=entity.id,
        contribution_id=contribution_id,
        identity_filter=scratch_identity,
    )
    db_session.commit()
    timings: dict[str, float] = {}
    source = _source(pa.table({"gameid": pa.array([42], type=pa.int64())}), timings)

    count, rows = _load(
        source,
        scratch=scratch,
        mapping=mapping,
        project=project,
        identity_columns=["gameid"],
    )

    assert count == 1
    assert rows == [(42, "game-row", str(entity.id))]
    assert "runtime.relationship_source_dimension_legacy_fallback" in timings


def test_overlapping_filter_uses_legacy_identity_and_endpoint_scope_is_enforced(
    db_session: Session, project: SimpleNamespace
) -> None:
    datatable, mapping, _run, scratch = _scope(db_session, project)
    in_scope = _entity(db_session, project, "in-scope")
    wrong_tenant = _entity(db_session, project, "wrong-tenant", tenant_id=None)
    for ordinal, entity, value in ((0, in_scope, 7), (1, wrong_tenant, 8)):
        contribution_id = uuid.uuid4()
        _contribution(
            db_session,
            project,
            datatable=datatable,
            mapping=mapping,
            contribution_id=contribution_id,
            identity_values={"gameid": value},
        )
        _scratch_row(
            scratch,
            ordinal=ordinal,
            row_key=f"row-{value}",
            entity_id=entity.id,
            contribution_id=contribution_id,
            identity_filter={"gameid": str(value)},
        )
    db_session.commit()
    timings: dict[str, float] = {}
    source = _source(pa.table({"gameid": pa.array([7, 8], type=pa.int64())}), timings)

    count, rows = _load(
        source,
        scratch=scratch,
        mapping=mapping,
        project=project,
        identity_columns=["gameid"],
        row_filter_keys=("gameid",),
    )

    assert count == 1
    assert rows == [(7, "row-7", str(in_scope.id))]
    assert "runtime.relationship_source_dimension_legacy_fallback" in timings


def test_nonreducing_duplicate_row_key_retains_last_materialized_endpoint(
    db_session: Session, project: SimpleNamespace
) -> None:
    _datatable, mapping, _run, scratch = _scope(db_session, project)
    first = _entity(db_session, project, "first")
    last = _entity(db_session, project, "last")
    for ordinal, entity in enumerate((first, last)):
        _scratch_row(
            scratch,
            ordinal=ordinal,
            row_key="same-row",
            entity_id=entity.id,
            contribution_id=uuid.uuid4(),
            identity_filter={"gameid": 7},
        )
    db_session.commit()
    source = _source(pa.table({"gameid": pa.array([7], type=pa.int64())}), {})

    count, rows = _load(
        source,
        scratch=scratch,
        mapping=mapping,
        project=project,
        identity_columns=["gameid"],
        deduped=False,
    )

    assert count == 1
    assert rows == [(7, "same-row", str(last.id))]


def test_resumed_generation_loads_committed_prefix_and_suffix_only(
    db_session: Session, project: SimpleNamespace
) -> None:
    _datatable, mapping, _run, scratch = _scope(db_session, project)
    expected: list[tuple[int, str, str]] = []
    for ordinal in range(2):
        entity = _entity(db_session, project, f"game-{ordinal}")
        row_key = f"row-{ordinal}"
        _scratch_row(
            scratch,
            ordinal=ordinal,
            row_key=row_key,
            entity_id=entity.id,
            contribution_id=uuid.uuid4(),
            identity_filter={"gameid": ordinal},
        )
        db_session.commit()
        expected.append((ordinal, row_key, str(entity.id)))
    source = _source(pa.table({"gameid": pa.array([0, 1], type=pa.int64())}), {})

    count, rows = _load(
        source,
        scratch=RunScratch(
            db_session,
            run_id=scratch.run_id,
            generation=scratch.generation,
            project_id=project.id,
            tenant_id=project.tenant_id,
        ),
        mapping=mapping,
        project=project,
        identity_columns=["gameid"],
    )

    assert count == 2
    assert sorted(rows) == expected
