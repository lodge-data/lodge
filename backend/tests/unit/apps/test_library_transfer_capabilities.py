"""One declaration decides which Library items can be copied or downloaded."""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.modules.assets import AssetDescriptor, AssetKind
from backend.modules.library.items import asset_item
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import ARCHIVE_READER_KINDS, assert_transfer_format
from backend.modules.library.transfers.capabilities import REFUSALS, refusal, supported_transfers
from backend.modules.library.transfers.configuration import FIELDS

# Kinds with a content copier in copy_run._clone, and with an archive writer in
# archive_content.export_entry. A new kind must be given one or a stated refusal.
COPIERS = {
    AssetKind.FILE,
    AssetKind.DOCUMENT,
    AssetKind.DOCUMENT_WORKSPACE,
    AssetKind.SPREADSHEET_WORKSPACE,
    AssetKind.DATATABLE,
    AssetKind.VIDEO,
    AssetKind.VIDEO_WORKSPACE,
    *FIELDS,
}
ARCHIVERS = {
    *COPIERS,
    *ARCHIVE_READER_KINDS,
    AssetKind.PUBLISHED_DATASET,
    AssetKind.ENTITY,
    AssetKind.RELATIONSHIP,
    AssetKind.TABULAR_ONTOLOGY_MAPPING,
}


def test_every_kind_is_handled_or_refused_with_a_reason():
    for kind in AssetKind:
        assert (kind in COPIERS) != (kind in REFUSALS["copy"]), kind
        assert (kind in ARCHIVERS) != (kind in REFUSALS["download"]), kind
    assert all(reason.endswith(".") for table in REFUSALS.values() for reason in table.values())


def test_structure_items_support_both_and_unknown_types_neither():
    assert supported_transfers("folder") == supported_transfers("shortcut") == ["copy", "download"]
    assert supported_transfers("not_a_kind") == []
    assert supported_transfers("datatable") == ["copy", "download"]
    assert supported_transfers("published_dataset") == ["download"]
    assert supported_transfers("network_graph_projection") == []


@pytest.mark.parametrize("copy", [True, False])
def test_admission_enforces_the_same_declaration(copy):
    for kind in AssetKind:
        operation = "copy" if copy else "download"
        row = SimpleNamespace(
            data_source_kind="blank", data_source_id=None, source_document_id=None, state_json={}
        )
        if refusal(kind.value, operation) is None:
            assert_transfer_format(ItemRef(kind.value, uuid.uuid4()), row, copy=copy)
        else:
            with pytest.raises(HTTPException) as refused:
                assert_transfer_format(ItemRef(kind.value, uuid.uuid4()), row, copy=copy)
            assert refused.value.status_code == 422


def test_listed_assets_publish_their_supported_transfers():
    now = datetime.now(timezone.utc)
    for kind in (AssetKind.DATATABLE, AssetKind.PUBLISHED_DATASET):
        descriptor = AssetDescriptor.model_construct(
            kind=kind, id=uuid.uuid4(), name="Item", created_at=now, updated_at=now
        )
        item = asset_item(descriptor, starred=False, placement=None)
        assert item.transfers == supported_transfers(kind.value)
