"""A mapping-backed network snapshot freezes only rows the publisher may export.

Publishing copies the snapshot to readers outside the table's access rules, so
an export-only row rule must keep its rows out of the publication even though
the publisher can read them.
"""

import uuid

import pytest
from sqlmodel import Session

from backend.core.network.mappings.core import build_graph_from_tables
from backend.core.publishing.mapping_export import RELEASE_EVIDENCE_KEY
from backend.core.publishing.network import NetworkPublishAdapter
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.tests.integration.tabular.test_selected_table_stream import _operation_rule
from backend.tests.integration.tabular.test_table_destination_rows import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    copied_world as copied_world,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    field_schema as field_schema,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    world as world,
)

pytestmark = pytest.mark.integration


def _mapping(w) -> uuid.UUID:
    with Session(w.owner_engine) as owner:
        mapping = NetworkMapping(
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            display_name="Rows network",
            node_table_id=w.table_id,
            node_id_col="id",
            node_label_col="name",
            edge_source_col="id",
            edge_target_col="id",
            filters=[{"col": "score", "type": "range", "display_name": "Score"}],
        )
        owner.add(mapping)
        owner.commit()
        return mapping.id


def test_mapping_snapshot_leaves_out_rows_the_publisher_may_read_but_not_export(
    copied_world, monkeypatch
):
    w = copied_world
    _operation_rule(w, monkeypatch, "export")
    w.grant(w.f.first)
    mapping_id = _mapping(w)

    with w.as_viewer() as viewer:
        mapping = viewer.session.get(NetworkMapping, mapping_id)
        readable = build_graph_from_tables(viewer.session, mapping)
        assert sorted(node["id"] for node in readable["nodes"]) == [0, 2, 4, 6, 8, 9]

        payload, _ = NetworkPublishAdapter().build_snapshot(
            viewer.session, mapping_id, project_id=w.f.project, actor=w.user
        )
        assert payload["nodes"] == []
        assert payload["edges"] == []
        assert payload["facets"]["score"] == {"type": "range", "min": None, "max": None}

    w.grant(w.f.first, w.f.second)
    with w.as_viewer() as viewer:
        payload, _ = NetworkPublishAdapter().build_snapshot(
            viewer.session, mapping_id, project_id=w.f.project, actor=w.user
        )
        assert sorted(node["id"] for node in payload["nodes"]) == list(range(10))
        assert payload["facets"]["score"] == {"type": "range", "min": 0, "max": 90}
        # The export rule's rows carry an embed requirement only when an embed
        # rule exists; their read requirements always travel with the snapshot.
        assert payload[RELEASE_EVIDENCE_KEY]["read"]


def test_mapping_snapshot_requires_the_publishing_person(copied_world):
    w = copied_world
    mapping_id = _mapping(w)
    with w.as_viewer() as viewer, pytest.raises(ValueError, match="publishing person"):
        NetworkPublishAdapter().build_snapshot(viewer.session, mapping_id, project_id=w.f.project)
