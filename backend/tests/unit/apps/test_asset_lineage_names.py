"""Tests for lineage graph display-name resolution."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.modules.assets import AssetKind
from backend.modules.lineage import asset_names as names


def test_load_asset_names_skips_kinds_without_display_column(monkeypatch) -> None:
    class ModelWithoutName:
        id = object()

    def fake_get_kind(kind: AssetKind) -> SimpleNamespace:
        assert kind is AssetKind.DOCUMENT
        return SimpleNamespace(
            name_column="name",
            model_loader=lambda: ModelWithoutName,
        )

    class ExplodingSession:
        def execute(self, _statement):
            raise AssertionError("missing name columns should not be queried")

    monkeypatch.setattr(names, "get_kind", fake_get_kind)

    assert (
        names.load_asset_names(
            ExplodingSession(),
            [(AssetKind.DOCUMENT, uuid.uuid4())],
        )
        == {}
    )


def test_load_asset_names_labels_ontology_operation_runs() -> None:
    operation_run_id = uuid.uuid4()

    class Rows:
        def all(self):
            return [
                (
                    operation_run_id,
                    "Send outreach email",
                    "send_outreach_email",
                    "St. Mary Outreach",
                )
            ]

    class SessionStub:
        def execute(self, _statement):
            return Rows()

    assert names.load_asset_names(
        SessionStub(),
        [(AssetKind.ONTOLOGY_OPERATION, operation_run_id)],
    ) == {
        (
            AssetKind.ONTOLOGY_OPERATION,
            operation_run_id,
        ): "Send outreach email: St. Mary Outreach"
    }
