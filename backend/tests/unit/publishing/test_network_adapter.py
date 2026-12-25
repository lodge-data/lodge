"""Direct mapping snapshot tests for :class:`NetworkPublishAdapter`.

Covers:

- happy-path snapshot freezing (bindings, nodes, edges, facets, stats)
- cross-project ``source_id`` is rejected with :class:`LookupError`
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.publishing.network import NetworkPublishAdapter
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.unit.publishing.network_adapter_helpers import (
    seed_edge_table,
    seed_mapping,
    seed_node_table,
    snapshot_as_owner,
)

pytestmark = pytest.mark.integration


class TestNetworkPublishAdapter:
    def test_build_snapshot_freezes_mapping_and_graph(
        self, db_session: Session, project: Project
    ) -> None:
        node_dt = seed_node_table(db_session, project)
        edge_dt = seed_edge_table(db_session, project)
        mapping = seed_mapping(db_session, project, node_dt, edge_dt)

        payload, source_name = snapshot_as_owner(db_session, project, mapping.id)

        assert source_name == "Team network"
        assert payload["schema_version"] == 1
        assert payload["mapping"]["display_name"] == "Team network"
        assert payload["mapping"]["node_id_col"] == "person_id"
        assert payload["mapping"]["color_by_col"] == "dept"
        assert len(payload["mapping"]["filters"]) == 2

        assert len(payload["nodes"]) == 4
        labels = {n["label"] for n in payload["nodes"]}
        assert labels == {"Alice", "Bob", "Carol", "Dan"}

        assert len(payload["edges"]) == 4
        assert all("weight" in e for e in payload["edges"])

        assert payload["stats"]["node_count"] == 4
        assert payload["stats"]["edge_count"] == 4

    def test_facets_are_frozen_for_catalog_filters(
        self, db_session: Session, project: Project
    ) -> None:
        node_dt = seed_node_table(db_session, project)
        edge_dt = seed_edge_table(db_session, project)
        mapping = seed_mapping(db_session, project, node_dt, edge_dt)

        payload, _ = snapshot_as_owner(db_session, project, mapping.id)

        assert payload["facets"]["dept"]["type"] == "multi"
        assert sorted(payload["facets"]["dept"]["values"]) == ["eng", "ops"]
        assert payload["facets"]["salary"]["type"] == "range"
        assert payload["facets"]["salary"]["min"] == 90
        assert payload["facets"]["salary"]["max"] == 120

    def test_missing_mapping_raises_lookup_error(
        self, db_session: Session, project: Project
    ) -> None:
        with pytest.raises(LookupError):
            NetworkPublishAdapter().build_snapshot(db_session, uuid.uuid4(), project_id=project.id)

    def test_cross_project_source_is_rejected(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        node_dt = seed_node_table(db_session, project)
        edge_dt = seed_edge_table(db_session, project)
        mapping = seed_mapping(db_session, project, node_dt, edge_dt)

        other = Project(id=uuid.uuid4(), name="Other", owner_id=admin_user.id)
        db_session.add(other)
        db_session.commit()

        with pytest.raises(LookupError):
            NetworkPublishAdapter().build_snapshot(db_session, mapping.id, project_id=other.id)
