"""Project-scope validation tests for the SQL transform executor."""

from __future__ import annotations

import uuid

import pytest

from backend.core.transforms.execution.sql import (
    TransformExecutionError,
    _extract_table_refs_and_ctes,
    _validate_project_scoped,
)

pytestmark = pytest.mark.unit


class TestValidateProjectScoped:
    """The PHI-leak vector - without this guard, a project-A user
    could SELECT * FROM another project's data_* table."""

    def _project_short(self, pid: uuid.UUID) -> str:
        return str(pid).replace("-", "")[:8]

    def test_select_against_own_project_table_accepted(self) -> None:
        pid = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        short = self._project_short(pid)
        # Should NOT raise.
        _validate_project_scoped(f"SELECT * FROM data_{short}_my_table", pid)

    def test_cross_project_table_rejected(self) -> None:
        own = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        # Different project's prefix.
        with pytest.raises(TransformExecutionError, match="outside this project"):
            _validate_project_scoped("SELECT * FROM data_99887766_other_proj_table", own)

    def test_system_table_users_rejected(self) -> None:
        pid = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        with pytest.raises(TransformExecutionError, match="outside this project"):
            _validate_project_scoped("SELECT * FROM users", pid)

    def test_system_table_audit_log_rejected(self) -> None:
        pid = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        with pytest.raises(TransformExecutionError, match="outside this project"):
            _validate_project_scoped("SELECT * FROM audit_log WHERE event_type = 'foo'", pid)

    def test_cte_alias_accepted(self) -> None:
        pid = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        short = self._project_short(pid)
        src = f"WITH alpha AS (SELECT * FROM data_{short}_t1) SELECT * FROM alpha"
        _validate_project_scoped(src, pid)

    def test_cte_with_recursive_accepted(self) -> None:
        pid = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        src = (
            "WITH RECURSIVE walk AS ("
            "SELECT 1 AS n UNION ALL SELECT n+1 FROM walk WHERE n < 5"
            ") SELECT * FROM walk"
        )
        _validate_project_scoped(src, pid)

    def test_multiple_ctes_accepted(self) -> None:
        pid = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        short = self._project_short(pid)
        src = (
            f"WITH a AS (SELECT * FROM data_{short}_t1), "
            f"b AS (SELECT * FROM data_{short}_t2) "
            "SELECT * FROM a JOIN b ON a.id = b.id"
        )
        _validate_project_scoped(src, pid)

    def test_join_target_cross_project_rejected(self) -> None:
        own = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        own_short = self._project_short(own)
        src = f"SELECT * FROM data_{own_short}_a a JOIN data_99887766_other b ON a.id = b.id"
        with pytest.raises(TransformExecutionError, match="outside this project"):
            _validate_project_scoped(src, own)

    def test_subquery_cross_project_rejected(self) -> None:
        own = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        own_short = self._project_short(own)
        src = f"SELECT * FROM data_{own_short}_a WHERE id IN (SELECT id FROM data_99887766_secrets)"
        with pytest.raises(TransformExecutionError, match="outside this project"):
            _validate_project_scoped(src, own)

    def test_no_from_clause_passes(self) -> None:
        """``SELECT 1`` and similar trivial expressions have no
        FROM/JOIN - nothing to validate. Should pass."""
        pid = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        _validate_project_scoped("SELECT 1 AS n", pid)
        _validate_project_scoped("SELECT 'literal' AS s", pid)

    def test_set_returning_function_in_from_rejected(self) -> None:
        """Set-returning functions like generate_series in FROM
        position are rejected by the namespace check (the
        function name doesn't match the project prefix). This
        is intentional v1 conservatism - useful funcs can be
        explicitly allowlisted later."""
        pid = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        with pytest.raises(TransformExecutionError, match="outside this project"):
            _validate_project_scoped("SELECT * FROM generate_series(1, 10)", pid)

    def test_extract_helper_quotes_handled(self) -> None:
        # Quoted identifier - the helper should strip quotes when
        # checking the prefix.
        pid = uuid.UUID("aabbccdd-1111-2222-3333-444444444444")
        short = self._project_short(pid)
        refs, ctes = _extract_table_refs_and_ctes(f'SELECT * FROM "data_{short}_q"')
        assert f"data_{short}_q" in refs
        assert ctes == set()
