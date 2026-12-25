from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesCache


def test_packed_string_values_have_array_overlap_index() -> None:
    index = next(
        candidate
        for candidate in EntityTimeSeriesCache.__table__.indexes
        if candidate.name == "ix_entity_timeseries_cache_property_string_values"
    )

    assert [column.name for column in index.columns] == ["value_string"]
    assert index.dialect_options["postgresql"]["using"] == "gin"
    assert str(index.dialect_options["postgresql"]["where"]) == "value_string IS NOT NULL"


def test_packed_string_index_narrows_by_property_and_value() -> None:
    index = next(
        candidate
        for candidate in EntityTimeSeriesCache.__table__.indexes
        if candidate.name == "ix_entity_timeseries_cache_property_value_gin"
    )
    assert [column.name for column in index.columns] == ["property_name", "value_string"]
    assert index.dialect_options["postgresql"]["using"] == "gin"
    assert str(index.dialect_options["postgresql"]["where"]) == "value_string IS NOT NULL"
