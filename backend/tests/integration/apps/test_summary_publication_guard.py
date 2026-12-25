"""A former summary owner cannot publish over its successor."""

import uuid

import pytest

from backend.modules.ontology.timeseries.summary_publication_guard import publication_guard

pytestmark = pytest.mark.integration


def test_publication_lock_serializes_one_shape_and_releases_after_exception(db_session):
    shape = uuid.uuid4().hex
    with pytest.raises(RuntimeError, match="interrupted"):
        with publication_guard(db_session, shape) as acquired:
            assert acquired
            with publication_guard(db_session, shape) as successor:
                assert not successor
            with publication_guard(db_session, uuid.uuid4().hex) as other_shape:
                assert other_shape
            raise RuntimeError("interrupted")
    with publication_guard(db_session, shape) as successor:
        assert successor
