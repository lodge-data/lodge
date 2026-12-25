"""Tests for the Python transform executor."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.misc.python_executor_helpers import *  # noqa: F403


class TestSizeCaps:
    def test_input_row_cap_rejects_oversize_upstream(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """An upstream with more rows than ``input_row_cap``
        must be rejected BEFORE the parent reads it into pandas.
        Without this gate, a 10M-row upstream can OOM the API
        server during staging."""
        upstream = _seed_input(
            db_session,
            project,
            suffix="ir_oversize",
            rows=[{"id": i, "label": str(i)} for i in range(10)],
        )
        t = _seed_transform(
            db_session,
            project,
            display_name="oversize_in",
            source_code="def transform(inputs): return inputs['src']",
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )
        # Cap below the actual row count.
        kw = dict(_FAST_KW)
        kw["input_row_cap"] = 5
        with pytest.raises(PythonExecutionError, match="size cap"):
            execute_python_transform(db_session, t, **kw)

    def test_output_row_cap_rejects_oversize_result(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The runner's RLIMIT_FSIZE caps on-disk parquet size,
        but pandas can expand several-fold over parquet on read.
        Pin a row cap on the deserialized output so a wide
        DataFrame compressed into the disk cap can't blow up
        the parent's memory."""
        t = _seed_transform(
            db_session,
            project,
            display_name="oversize_out",
            source_code=textwrap.dedent(
                """
                import pandas as pd
                def transform(inputs):
                    return pd.DataFrame({"id": list(range(50))})
                """
            ),
            inputs=[],
        )
        kw = dict(_FAST_KW)
        kw["output_row_cap"] = 10  # below the 50 the transform returns
        with pytest.raises(PythonExecutionError, match="row or column cap"):
            execute_python_transform(db_session, t, **kw)

    def test_output_col_cap_rejects_too_wide(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(
            db_session,
            project,
            display_name="too_wide",
            source_code=textwrap.dedent(
                """
                import pandas as pd
                def transform(inputs):
                    return pd.DataFrame({f"c{i}": [0] for i in range(20)})
                """
            ),
            inputs=[],
        )
        kw = dict(_FAST_KW)
        kw["output_col_cap"] = 5
        with pytest.raises(PythonExecutionError, match="row or column cap"):
            execute_python_transform(db_session, t, **kw)


class TestResourceLimits:
    def test_effective_proc_cap_keeps_native_runtime_headroom(self) -> None:
        """The uid-wide RLIMIT_NPROC cap must leave enough room
        for pandas/pyarrow native helper threads to start before
        user code runs."""
        assert _effective_proc_cap(64) >= 1024


class TestKindGuard:
    def test_non_python_kind_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(
            db_session,
            project,
            display_name="sql_target",
            source_code="SELECT 1",
            inputs=[],
            kind="sql",
        )
        with pytest.raises(PythonExecutionError, match="must be 'python'"):
            execute_python_transform(db_session, t, **_FAST_KW)
