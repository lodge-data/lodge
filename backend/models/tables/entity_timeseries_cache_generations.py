"""Transaction-safe cache mutation generations, scoped through their entity owner."""

import uuid

from sqlalchemy import BigInteger, Column, ForeignKey, Index, text
from sqlmodel import Field, SQLModel


class EntityTimeSeriesCacheGeneration(SQLModel, table=True):
    __tablename__ = "entity_timeseries_cache_generations"
    __table_args__ = (Index("ix_entity_ts_cache_generations_mapping", "mapping_id"),)

    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), primary_key=True)
    )
    mapping_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"), primary_key=True
        )
    )
    generation: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False, server_default=text("0"))
    )


def _mutation_body(tables):
    changed = " UNION ".join(
        f"SELECT entity_id,mapping_id,source_ref_id,ref_id FROM {table}" for table in tables
    )
    return f"""
BEGIN
  WITH changed AS MATERIALIZED ({changed}), owners AS (
    SELECT entity_id,mapping_id FROM changed WHERE mapping_id IS NOT NULL
    UNION SELECT s.entity_id,s.mapping_id FROM changed c
      JOIN entity_timeseries_source_refs s ON s.id=c.source_ref_id
    UNION SELECT r.entity_id,r.mapping_id FROM changed c
      JOIN entity_timeseries_property_refs r ON r.id=c.ref_id
  )
  INSERT INTO entity_timeseries_cache_generations(entity_id,mapping_id,generation)
  SELECT e.id,m.id,1 FROM owners o
    JOIN entities e ON e.id=o.entity_id
    JOIN tabular_ontology_mappings m ON m.id=o.mapping_id
      AND m.project_id=e.project_id AND m.tenant_id IS NOT DISTINCT FROM e.tenant_id
  ORDER BY e.id,m.id
  ON CONFLICT(entity_id,mapping_id) DO UPDATE
    SET generation=entity_timeseries_cache_generations.generation+1;
  RETURN NULL;
END;
"""


# Event/type, transition clause and exact function body form one schema contract.
CACHE_GENERATION_TRIGGERS = {
    "insert": (4, "REFERENCING NEW TABLE AS new_cache_rows", _mutation_body(["new_cache_rows"])),
    "delete": (8, "REFERENCING OLD TABLE AS old_cache_rows", _mutation_body(["old_cache_rows"])),
    "update": (
        16,
        "REFERENCING OLD TABLE AS old_cache_rows NEW TABLE AS new_cache_rows",
        _mutation_body(["old_cache_rows", "new_cache_rows"]),
    ),
    "truncate": (
        32,
        "",
        """
BEGIN
  UPDATE entity_timeseries_cache_generations SET generation=generation+1;
  RETURN NULL;
END;
""",
    ),
}


def cache_generation_ddl():
    """Install the same statement-level schema contract in migrations and test databases."""
    for event, (_, transitions, body) in CACHE_GENERATION_TRIGGERS.items():
        name = f"cache_generation_{event}"
        yield f"CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $body${body}$body$"
        yield (
            f"CREATE TRIGGER trg_{name} AFTER {event.upper()} ON entity_timeseries_cache "
            f"{transitions} FOR EACH STATEMENT EXECUTE FUNCTION {name}()"
        )
        yield f"ALTER TABLE entity_timeseries_cache ENABLE ALWAYS TRIGGER trg_{name}"
