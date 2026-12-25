"""Packed read cache for legacy and normalized time-series source references."""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class EntityTimeSeriesCache(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Packed observations for one property and source bucket.

    Parallel timestamp and typed value arrays retain observation order without
    storing one database tuple per observation. The source transaction and
    normalized definition fingerprint identify the inputs used to build them.
    Readers fall back to the source when those inputs change.
    """

    __tablename__ = "entity_timeseries_cache"
    __table_args__ = (
        CheckConstraint(
            "(ref_id IS NOT NULL AND source_ref_id IS NULL) OR "
            "(ref_id IS NULL AND source_ref_id IS NOT NULL AND definition_fingerprint IS NOT NULL)",
            name="ck_entity_timeseries_cache_source",
        ),
        Index("ix_entity_timeseries_cache_source", "source_ref_id", "property_name", unique=True),
        # The ref already defines what a distinct source bucket is (entity,
        # property, mapping, identity filter); mirroring its key here keeps a
        # merged entity's two stints from collapsing into one cached series.
        UniqueConstraint(
            "ref_id",
            name="uq_entity_timeseries_cache_ref",
        ),
        # The entity profile asks for every property of one entity at once, so
        # the covering order is (entity, property) -- one index range scan per
        # page load rather than one lookup per property.
        Index(
            "ix_entity_timeseries_cache_entity_property",
            "entity_id",
            "property_name",
        ),
        # Backfill and invalidation both work a mapping at a time.
        Index("ix_entity_timeseries_cache_mapping", "mapping_id"),
        Index(
            "ix_entity_timeseries_cache_property_window",
            "property_name",
            text(
                "((array_remove(observed_at, NULL))[cardinality(array_remove(observed_at, NULL))])"
            ),
            text("((array_remove(observed_at, NULL))[1])"),
            postgresql_include=["source_ref_id", "source_transaction_id"],
        ),
        # Cohort discovery filters packed categorical dimensions before it
        # reads any values. Combining the property name with PostgreSQL's
        # array-overlap operator keeps an exact team/season lookup proportional
        # to its matches instead of to the complete time-series cache.
        Index(
            "ix_entity_timeseries_cache_property_string_values",
            "value_string",
            postgresql_using="gin",
            postgresql_where=text("value_string IS NOT NULL"),
        ),
        Index(
            "ix_entity_timeseries_cache_property_value_gin",
            "property_name",
            "value_string",
            postgresql_using="gin",
            postgresql_where=text("value_string IS NOT NULL"),
        ),
    )

    ref_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_timeseries_property_refs.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    source_ref_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_timeseries_source_refs.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    definition_fingerprint: Optional[str] = Field(default=None, max_length=64)
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
    )
    mapping_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    property_name: str = Field(max_length=128)
    #: One of TIME_SERIES_VALUE_TYPES; selects which value array is populated.
    value_type: str = Field(max_length=32)
    #: Ascending. Shared by every property of an entity, but stored per row --
    #: normalising it out would save roughly the timestamp half of the table
    #: at the cost of a join on the hot read.
    observed_at: list[datetime] = Field(
        sa_column=Column(ARRAY(DateTime(timezone=False)), nullable=False),
    )
    value_number: Optional[list[float]] = Field(
        default=None, sa_column=Column(ARRAY(Float), nullable=True)
    )
    value_string: Optional[list[str]] = Field(
        default=None, sa_column=Column(ARRAY(Text), nullable=True)
    )
    value_boolean: Optional[list[bool]] = Field(
        default=None, sa_column=Column(ARRAY(Boolean), nullable=True)
    )
    value_datetime: Optional[list[datetime]] = Field(
        default=None, sa_column=Column(ARRAY(DateTime(timezone=False)), nullable=True)
    )
    #: Transaction the source DataTable was read at. A cached series is stale
    #: when the table has committed past this, which is what lets a reader
    #: fall back rather than serve a value that no longer matches the source.
    source_transaction_id: Optional[uuid.UUID] = Field(default=None)


class EntityTimeSeriesSourceCache(TimestampMixin, TenantMixin, SQLModel, table=True):
    """Source-oriented projection of aligned normalized time-series properties.

    The property dimension is packed into matrices while observations remain
    ordered by ``observed_at``. Cohort readers therefore expand the timeline
    once per source instead of once per requested property.
    """

    __tablename__ = "entity_timeseries_source_cache"
    __table_args__ = (
        Index("ix_entity_timeseries_source_cache_entity", "entity_id"),
        Index("ix_entity_timeseries_source_cache_mapping", "mapping_id"),
    )

    source_ref_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_timeseries_source_refs.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
    )
    timestamp_column: str = Field(primary_key=True, max_length=128)
    definition_fingerprint: str = Field(max_length=64)
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
    )
    mapping_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"), nullable=False
        ),
    )
    source_transaction_id: uuid.UUID = Field(nullable=False)
    observed_at: list[datetime | None] = Field(
        sa_column=Column(ARRAY(DateTime(timezone=False)), nullable=False)
    )
    property_names: list[str] = Field(sa_column=Column(ARRAY(Text), nullable=False))
    value_types: list[str] = Field(sa_column=Column(ARRAY(Text), nullable=False))
    value_number: list[list[float | None]] = Field(
        sa_column=Column(ARRAY(Float, dimensions=2), nullable=False)
    )
    value_string: list[list[str | None]] = Field(
        sa_column=Column(ARRAY(Text, dimensions=2), nullable=False)
    )
    value_boolean: list[list[bool | None]] = Field(
        sa_column=Column(ARRAY(Boolean, dimensions=2), nullable=False)
    )
    value_datetime: list[list[datetime | None]] = Field(
        sa_column=Column(ARRAY(DateTime(timezone=False), dimensions=2), nullable=False)
    )
