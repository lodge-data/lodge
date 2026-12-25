"""Legacy output prefixes cannot authorize ID-based claim cleanup."""

import pytest
from sqlalchemy import text

from backend.modules.ontology.tabular_mapping.materialization import resume
from backend.tests.integration.tabular.test_tabular_time_series_relationships import (
    _install_native_sql_helpers,  # noqa: F401
)
from backend.tests.unit.tabular.test_tabular_materialization_resume import (
    _ROWS,
    _FencedCheckpoint,
    _kill_first_attempt,
    _mapping_fixture,
    _materialize,
    row_calls,  # noqa: F401
    small_batches,  # noqa: F401
)

pytestmark = pytest.mark.integration


def test_old_claim_ledger_forces_complete_output_replay(
    db_session,
    project,
    monkeypatch,
    small_batches,  # noqa: F811
    row_calls,  # noqa: F811
):
    current = resume.OUTPUT_SCRATCH_CONTRACT
    assert current.endswith(":observed-claim-ids-v1")
    table, mapping = _mapping_fixture(db_session, project, suffix="-claim-observation")
    monkeypatch.setattr(resume, "OUTPUT_SCRATCH_CONTRACT", resume.RELATIONSHIP_IDENTITY_CONTRACT)
    run = _kill_first_attempt(db_session, table=table, mapping=mapping, kill_after=1)
    db_session.execute(
        text(
            "DELETE FROM tabular_materialization_run_keys "
            "WHERE run_id=:run AND kind='identifier_claim_id'"
        ),
        {"run": run.id},
    )
    db_session.commit()
    monkeypatch.setattr(resume, "OUTPUT_SCRATCH_CONTRACT", current)
    row_calls.clear()
    completed = _materialize(
        db_session,
        table=table,
        mapping=mapping,
        rows=_ROWS,
        checkpoint=_FencedCheckpoint(db_session),
        existing_run=run,
    )
    db_session.commit()
    assert row_calls == [0, 1, 2, 3, 4, 5]
    assert completed.status == "completed"
    claims = (
        db_session.execute(
            text(
                "SELECT normalized_value FROM entity_identifier_claims "
                "WHERE project_id=:project AND revoked_at IS NULL"
            ),
            {"project": project.id},
        )
        .scalars()
        .all()
    )
    assert set(claims) == {f"p{i}" for i in range(6)}
