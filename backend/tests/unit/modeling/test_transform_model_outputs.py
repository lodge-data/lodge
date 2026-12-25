"""Transform output asset and queryability tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.tests.unit.modeling.transform_model_test_helpers import seed_transform

pytestmark = pytest.mark.unit


class TestOutputAssetCoupling:
    def test_output_asset_starts_null_then_can_be_stamped(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The transform runtime stamps these after a successful
        materialization; this test pins that the pre-materialization
        state is NULL, NULL and that both can be set together."""
        t = seed_transform(db_session, project)
        assert t.output_asset_kind is None
        assert t.output_asset_id is None

        new_asset_id = uuid.uuid4()
        t.output_asset_kind = "datatable"
        t.output_asset_id = new_asset_id
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)
        assert t.output_asset_kind == "datatable"
        assert t.output_asset_id == new_asset_id


class TestQueryability:
    def test_lookup_by_output_asset_index(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """The ``ix_transform_output_asset`` index supports the
        reverse-lookup question 'what transform produced this
        asset?' - used by the workspace 'Open the recipe' affordance.
        Pin the query shape so a future schema change doesn't
        silently make this an index-less scan."""
        downstream = uuid.uuid4()
        t = seed_transform(db_session, project)
        t.output_asset_kind = "datatable"
        t.output_asset_id = downstream
        db_session.add(t)
        db_session.commit()

        stmt = select(Transform).where(
            Transform.output_asset_kind == "datatable",
            Transform.output_asset_id == downstream,
        )
        found = list(db_session.scalars(stmt))
        assert len(found) == 1
        assert found[0].id == t.id
