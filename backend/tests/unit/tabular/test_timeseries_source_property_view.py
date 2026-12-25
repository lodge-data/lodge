"""Normalized read views preserve the legacy shape without ORM initialization."""

import uuid
from types import SimpleNamespace

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.timeseries.source_refs import source_property_view


def test_normalized_view_preserves_fields_without_initializing_orm(monkeypatch):
    source = SimpleNamespace(
        **{
            key: uuid.uuid4()
            for key in (
                "id",
                "tenant_id",
                "project_id",
                "project_branch_id",
                "entity_id",
                "mapping_id",
                "datatable_id",
            )
        },
        created_at=utcnow(),
        updated_at=utcnow(),
        identity_filter_key='{"team":17}',
        identity_filter={"team": 17},
    )
    definition = SimpleNamespace(
        property_name="division",
        timestamp_column="observed_at",
        value_column="division",
        value_type="number",
    )
    run_id = uuid.uuid4()
    values = {key: value for key, value in vars(source).items() if key != "id"}
    values.update(
        vars(definition),
        id=uuid.uuid5(
            uuid.NAMESPACE_URL, f"lodge:timeseries:{source.id}:{definition.property_name}"
        ),
        materialization_run_id=run_id,
    )
    expected = EntityTimeSeriesPropertyRef(**values).model_dump()

    def forbidden(*_args, **_kwargs):
        raise AssertionError("A transient normalized view must not initialize an ORM instance")

    monkeypatch.setattr(EntityTimeSeriesPropertyRef, "__init__", forbidden)
    actual = source_property_view(source, definition, run_id)
    assert actual.model_dump() == expected
    assert actual.identity_filter is not source.identity_filter
    assert source_property_view(source, definition, run_id).id == actual.id
