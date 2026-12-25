"""Failed items alone never stop a connection: each failure is about one item."""

from types import SimpleNamespace

import pytest

from backend.workers.connectors.retry import connector_error_from_sync_result

pytestmark = pytest.mark.unit


def result(processed: int, failed: int, *errors: str) -> SimpleNamespace:
    return SimpleNamespace(processed=processed, failed=failed, errors=list(errors))


@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("report.pdf: API returned HTTP 403", "permission_drift"),
        ("report.pdf: API returned HTTP 404", "config_invalid"),
        ("report.pdf: API returned HTTP 503", "upstream_5xx"),
        ("report.pdf: could not parse", "unknown"),
    ],
)
def test_a_sync_whose_every_item_failed_is_never_a_terminal_stop(message, kind) -> None:
    error = connector_error_from_sync_result(result(0, 1, message))

    assert error.kind == kind
    assert error.is_terminal is False


@pytest.mark.parametrize(("processed", "failed"), [(3, 1), (0, 0)])
def test_a_sync_that_read_something_or_failed_nothing_has_no_error(processed, failed) -> None:
    assert connector_error_from_sync_result(result(processed, failed, "x HTTP 403")) is None
