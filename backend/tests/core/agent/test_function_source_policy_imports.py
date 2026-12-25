from __future__ import annotations

import pytest

from backend.core.agent.workflow_automation.function_source_policy import (
    validate_function_import_roots,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("module", ["gzip", "zlib", "bz2", "lzma"])
def test_pure_cpu_decompression_modules_are_approved(module: str) -> None:
    """In-memory decompression codecs are safe stdlib imports.

    They do no I/O, network, or subprocess work when handed bytes, so an
    function that decompresses a ``.gz``/``.bz2``/``.xz`` payload (the common
    case for an S3 ``.jsonl.gz`` ingestion) must validate without a package
    request, the same as the already-approved ``base64``/``json``.
    """
    source = (
        f"import base64\n"
        f"import {module}\n"
        "def run(context):\n"
        f"    raw = base64.b64decode('')\n"
        f"    return {{'outputs': []}}\n"
    )
    # Must not raise.
    validate_function_import_roots(source, [], index=0)


def test_unapproved_stdlib_import_still_blocked() -> None:
    source = "import importlib\ndef run(context):\n    return {'outputs': []}\n"
    with pytest.raises(ValueError, match="imports are not approved: importlib"):
        validate_function_import_roots(source, [], index=0)


def test_traceback_is_approved_for_formatting_caught_errors() -> None:
    """Formatting a caught exception into an output needs no package request."""
    source = (
        "import traceback\n"
        "def run(context):\n"
        "    try:\n"
        "        raise ValueError('bad row')\n"
        "    except ValueError:\n"
        "        return {'outputs': [], 'error': traceback.format_exc()}\n"
    )
    # Must not raise.
    validate_function_import_roots(source, [], index=0)
