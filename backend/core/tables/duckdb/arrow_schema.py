"""Stable Arrow schemas for snapshot-pinned DataTable reads."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pyarrow as pa

    from backend.models.tables.data_tables import DataTable


def _schema_from_datatable(datatable: "DataTable") -> "pa.Schema":
    """Build the metadata schema while leaving opaque columns discoverable."""
    import pyarrow as pa

    type_map = {
        "BIGINT": pa.int64(),
        "INT": pa.int64(),
        "INT2": pa.int64(),
        "INT4": pa.int64(),
        "INT8": pa.int64(),
        "INTEGER": pa.int64(),
        "SMALLINT": pa.int64(),
        "DOUBLE": pa.float64(),
        "DOUBLE PRECISION": pa.float64(),
        "FLOAT": pa.float64(),
        "FLOAT4": pa.float64(),
        "FLOAT8": pa.float64(),
        "NUMERIC": pa.float64(),
        "DECIMAL": pa.float64(),
        "REAL": pa.float64(),
        "BOOLEAN": pa.bool_(),
        "BOOL": pa.bool_(),
        "DATE": pa.date32(),
        "TIMESTAMP": pa.timestamp("us", tz="UTC"),
        "TIMESTAMPTZ": pa.timestamp("us", tz="UTC"),
        "TIMESTAMP WITH TIME ZONE": pa.timestamp("us", tz="UTC"),
        "DATETIME": pa.timestamp("us", tz="UTC"),
        "BINARY": pa.binary(),
        "BYTEA": pa.binary(),
    }
    fields = []
    for column in datatable.columns or []:
        if not isinstance(column, dict) or not column.get("name"):
            continue
        type_name = str(column.get("type") or "TEXT").upper()
        fields.append(pa.field(str(column["name"]), type_map.get(type_name, pa.string())))
    return pa.schema(fields)


def _text_for_untyped(data_type: "pa.DataType") -> "pa.DataType":
    """Type as text every part of ``data_type`` that Arrow saw only nulls for.

    A file whose values are all null, or whose lists are all empty, leaves
    that part of the footer typed ``null`` (``list<null>`` for ``[]``). No
    later file's values can be cast to ``null``, so a later ``list<int64>``
    failed the whole read. Any scalar casts to text losslessly, inside a list,
    struct or map as at the top level.
    """
    import pyarrow as pa

    if pa.types.is_null(data_type):
        return pa.string()
    if pa.types.is_list(data_type):
        return pa.list_(data_type.value_field.with_type(_text_for_untyped(data_type.value_type)))
    if pa.types.is_large_list(data_type):
        return pa.large_list(
            data_type.value_field.with_type(_text_for_untyped(data_type.value_type))
        )
    if pa.types.is_fixed_size_list(data_type):
        return pa.list_(
            data_type.value_field.with_type(_text_for_untyped(data_type.value_type)),
            data_type.list_size,
        )
    if pa.types.is_struct(data_type):
        return pa.struct([field.with_type(_text_for_untyped(field.type)) for field in data_type])
    if pa.types.is_map(data_type):
        return pa.map_(
            data_type.key_field.with_type(_text_for_untyped(data_type.key_type)),
            data_type.item_field.with_type(_text_for_untyped(data_type.item_type)),
            keys_sorted=data_type.keys_sorted,
        )
    return data_type


def _merge_declared_and_footer_schema(declared: "pa.Schema", footer: "pa.Schema") -> "pa.Schema":
    """Anchor known scalars without erasing opaque TEXT values.

    DataTable metadata has no representation for object/list/map/struct
    values, and historically those columns were discovered from parquet
    footers by ``unify_schemas``. Preserve that behavior for a TEXT
    declaration while still using permissive unification for known scalar
    declarations and schema drift.
    """
    import pyarrow as pa

    footer_fields = {field.name: field for field in footer}
    fields: list[Any] = []
    for declared_field in declared:
        footer_field = footer_fields.pop(declared_field.name, None)
        if footer_field is None:
            fields.append(declared_field)
            continue
        if pa.types.is_timestamp(declared_field.type) and pa.types.is_timestamp(footer_field.type):
            # Metadata collapses timestamp precision and timezone into a SQL
            # label. The persisted Arrow field retains both; don't invent UTC
            # for a timezone-free transform result or discard a stored zone.
            fields.append(footer_field)
            continue
        if (
            pa.types.is_string(declared_field.type)
            and not pa.types.is_string(footer_field.type)
            and not pa.types.is_null(footer_field.type)
        ):
            fields.append(footer_field.with_type(_text_for_untyped(footer_field.type)))
            continue
        try:
            fields.append(
                pa.unify_schemas(
                    [pa.schema([declared_field]), pa.schema([footer_field])],
                    promote_options="permissive",
                ).field(declared_field.name)
            )
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError, pa.ArrowTypeError):
            # Stored values are authoritative when old inferred metadata
            # disagrees with the physical type (for example, an all-null
            # first CSV chunk was recorded as DOUBLE before text arrived).
            fields.append(footer_field.with_type(_text_for_untyped(footer_field.type)))
    # Undeclared columns are TEXT, as ``_schema_from_datatable`` types them,
    # wherever the first file left no type to keep.
    fields.extend(
        field.with_type(_text_for_untyped(field.type)) for field in footer_fields.values()
    )
    return pa.schema(fields)


__all__ = ["_merge_declared_and_footer_schema", "_schema_from_datatable"]
