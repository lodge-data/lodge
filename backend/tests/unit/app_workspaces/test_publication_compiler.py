"""The publication compiler runs real source and respects cancellation."""

import pytest

from backend.modules.app_workspaces.compiler import (
    AppBuildCancelled,
    AppBuildError,
    compile_saved_app,
)


def test_compiles_saved_source_and_css():
    output = compile_saved_app(
        {
            "src/main.tsx": 'import "./style.css"; export default function App() { return null; }',
            "src/style.css": "p { color: red; }",
        },
        {},
        cancelled=lambda: False,
    )
    assert "function App" in output["javascript"]
    assert "color: red" in output["css"]
    assert isinstance(output["warnings"], list)


def test_compiler_reports_invalid_source():
    with pytest.raises(AppBuildError, match="ERROR|error|Expected"):
        compile_saved_app(
            {"src/main.tsx": "export default function ("}, {}, cancelled=lambda: False
        )


def test_compiler_stops_when_cancelled():
    with pytest.raises(AppBuildCancelled):
        compile_saved_app(
            {"src/main.tsx": "export default function App() { return null; }"},
            {},
            cancelled=lambda: True,
        )
