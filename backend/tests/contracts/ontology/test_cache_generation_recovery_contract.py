"""Database mutation guards must protect complete recovery proofs at publication."""
# ruff: noqa: F811

import pytest

from backend.tests.integration.admin.test_cache_generation_guards import (
    test_generation_shared_lock_blocks_real_independent_cache_writer as _writer,
)
from backend.tests.integration.admin.test_cache_generation_guards import (
    test_trigger_disable_and_reenable_cannot_preserve_schema_revision as _schema,
)
from backend.tests.integration.ontology.test_certified_identity_delta import native_case  # noqa: F401
from backend.tests.integration.pipelines.test_recovery_timeline_revision import (
    committed_project,  # noqa: F401
)
from backend.tests.integration.pipelines.test_timeline_recovery_worker import (
    db_session,  # noqa: F401
    project,  # noqa: F401
    session_factory,  # noqa: F401
)
from backend.tests.integration.pipelines.test_timeline_recovery_worker import (
    test_actual_source_recovery_preserves_outputs_and_fills_only_missing_matrix as _worker,
)


@pytest.mark.parametrize("layout", ["legacy", "normalized"])
def test_recovery_generation_lock_serializes_independent_cache_writes(
    committed_project, monkeypatch, layout
):
    _writer(committed_project, monkeypatch, layout)


@pytest.mark.parametrize("event", ["insert", "update", "delete", "truncate"])
def test_recovery_requires_enabled_unchanged_mutation_tracking(
    committed_project, monkeypatch, event
):
    _schema(committed_project, monkeypatch, event)


@pytest.mark.parametrize("native_case", ["time_series"], indirect=True)
def test_recovery_rechecks_own_transaction_mutations_before_publication(
    db_session, session_factory, project, monkeypatch, native_case
):
    _worker(
        db_session,
        session_factory,
        project,
        monkeypatch,
        native_case,
        interrupt="own_cache",
        stale=False,
        source_failure=False,
    )
