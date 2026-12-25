"""Generate the Main member adoption triggers from model metadata.

Replaces the hand-written adoption triggers of 0590 with the family generated
by ``backend/migrations/adoption_triggers.py`` for every labelled unique key of
the membership-visible tables. ``ADOPTION_KEYS`` is the snapshot of those keys
at this revision; it keeps 0590's keys for property values, time-series
property refs and relationship bundles, and adds the relationship-assertion
and bundle primary keys (both on ``branch_scope_id``).

Revision ID: 0600
Revises: 0599
"""

import importlib.util
from pathlib import Path

from alembic import op

from backend.migrations.adoption_triggers import AdoptionKey, families
from backend.migrations.generated_triggers import drop_statements, install_statements

revision = "0600"
down_revision = "0599"
branch_labels = None
depends_on = None

ADOPTION_KEYS = (
    AdoptionKey(
        "entity_timeseries_property_refs",
        "ix_entity_ts_refs_entity_property_source",
        "project_branch_id",
        ("entity_id", "property_name", "mapping_id", "identity_filter_key"),
    ),
    AdoptionKey(
        "ontology_property_values",
        "ix_ontology_prop_values_entity_property",
        "project_branch_id",
        ("entity_id", "property_name"),
        present=("entity_id",),
    ),
    AdoptionKey(
        "ontology_property_values",
        "ix_ontology_prop_values_relationship_property",
        "project_branch_id",
        ("relationship_id", "property_name"),
        present=("relationship_id",),
    ),
    AdoptionKey(
        "tabular_relationship_assertions",
        "tabular_relationship_assertions_pkey",
        "branch_scope_id",
        ("assertion_id",),
    ),
    AdoptionKey(
        "tabular_relationship_bundles",
        "tabular_relationship_bundles_pkey",
        "branch_scope_id",
        ("bundle_id",),
    ),
    AdoptionKey(
        "tabular_relationship_bundles",
        "uq_tabular_relationship_bundle_source_row",
        "branch_scope_id",
        ("mapping_id", "row_key", "chunk_ordinal"),
    ),
)

# The tables 0590 covered, and its function names.
_SUPERSEDED = (
    "ontology_property_values",
    "entity_timeseries_property_refs",
    "tabular_relationship_bundles",
)


def upgrade() -> None:
    for table in _SUPERSEDED:
        function = f"lodge_adopt_main_member_{table}"
        op.execute(f"DROP TRIGGER IF EXISTS trg_{function} ON {table}")
        op.execute(f"DROP FUNCTION IF EXISTS {function}()")
    for statement in install_statements(families(ADOPTION_KEYS)):
        op.execute(statement)


def downgrade() -> None:
    for statement in drop_statements(families(ADOPTION_KEYS)):
        op.execute(statement)
    path = Path(__file__).with_name("0590_main_member_adoption_triggers.py")
    spec = importlib.util.spec_from_file_location("_adoption_0590", path)
    assert spec is not None and spec.loader is not None
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    for statement in previous.adoption_trigger_statements():
        op.execute(statement)
