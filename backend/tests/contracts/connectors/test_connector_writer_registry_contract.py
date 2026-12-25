"""Every registered connector writer honors the shared write contract.

The object-action adapter, pipeline writeback, grants, and connector catalog
reach providers only through the writer registry, so each writer must be a
registered source, declare usable record types, refuse empty records before a
receipt is reserved, and derive a stable replay key.
"""

import inspect

import pytest

from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.writers import (
    _WRITERS,
    ConnectorWriteError,
    _load_writers,
    get_writer,
    write_action,
    write_actions,
    write_record_types,
)

pytestmark = pytest.mark.unit

EXPECTED_TWO_WAY = {
    "docusign",
    "dropbox_sign",
    "erpnext",
    "google_calendar",
    "meta_ads",
    "quickbooks",
    "wix",
}
# Writers whose provider requires named fields; QuickBooks passes any nonempty
# accounting record to Intuit's own validation.
FIELD_CHECKED = sorted(EXPECTED_TWO_WAY - {"quickbooks"})


def _writers():
    _load_writers()
    return dict(_WRITERS)


def test_expected_two_way_connectors_are_registered():
    assert EXPECTED_TWO_WAY <= set(_writers())


@pytest.mark.parametrize("connector_type", sorted(EXPECTED_TWO_WAY))
def test_writer_matches_a_registered_source(connector_type):
    writer = get_writer(connector_type)
    assert writer.connector_type == connector_type
    assert SourceRegistry.get(connector_type).spec().connector_type == connector_type


@pytest.mark.parametrize("connector_type", sorted(EXPECTED_TWO_WAY))
def test_record_types_are_grantable_and_listed(connector_type):
    kinds = write_record_types(connector_type)
    assert kinds
    actions = write_actions(connector_type)
    for kind in kinds:
        assert kind.name and kind.operations and kind.output_fields
        assert len(set(kind.operations)) == len(kind.operations)
        for operation in kind.operations:
            assert write_action(connector_type, kind.name, operation) in actions


@pytest.mark.parametrize("connector_type", FIELD_CHECKED)
def test_writer_refuses_a_record_missing_required_fields(connector_type):
    writer = get_writer(connector_type)
    for kind in writer.record_types:
        for operation in kind.operations:
            with pytest.raises(ConnectorWriteError):
                writer.validate(kind.name, operation, {"unexpected": "value"})


@pytest.mark.parametrize("connector_type", sorted(EXPECTED_TWO_WAY))
def test_create_key_is_the_callers_stable_key(connector_type):
    writer = get_writer(connector_type)
    for kind in writer.record_types:
        if "create" in kind.operations:
            key = writer.receipt_key(
                record_type=kind.name,
                operation="create",
                record={"a": 1},
                target_key="k-1",
                request_key="run-1",
            )
            assert key == "k-1"


@pytest.mark.parametrize("connector_type", sorted(EXPECTED_TWO_WAY))
def test_write_signature_takes_the_receipt_request_id(connector_type):
    parameters = inspect.signature(get_writer(connector_type).write).parameters
    assert {"record_type", "operation", "record", "request_id"} <= set(parameters)
