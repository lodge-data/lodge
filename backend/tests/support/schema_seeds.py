"""Schema state production gets from migrations and ``create_all`` does not.

The session ``engine`` fixture in ``backend/tests/conftest.py`` builds the test
schema with ``create_all``, then applies these.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

_TEST_EDGE_TYPE_SEEDS: tuple[tuple[str, str, str], ...] = (
    # (name, display, category) — mirror of the rows the lineage
    # redesign migrations (0181 + 0182 + 0183) seed in production.
    # ``SQLModel.metadata.create_all`` builds the schema but never
    # runs migrations, so the test DB has the registry table empty.
    # ``record_edge`` validates against the registry,
    # so without these seeds every test that touches lineage would
    # fail with UnknownEdgeTypeError. Kept in lockstep with the
    # migration seeds — adding a new system type in a migration
    # means adding it here too.
    ("derived_from", "Derived from", "system"),
    ("publishes", "Publishes", "system"),
    ("edited_from", "Edited from", "system"),
    ("deidentified_from", "Deidentified from", "system"),
    ("produces", "Produces", "system"),
    ("consumed_by", "Consumed by", "system"),
    ("agent_action", "Agent action", "system"),
    ("generated_from", "Generated from", "system"),
    ("placed_on", "Placed on", "system"),
    ("cites", "Cites", "citation"),
    ("quotes_from", "Quotes from", "citation"),
    ("summarizes", "Summarizes", "citation"),
    ("evidence_for", "Evidence for", "citation"),
    ("contradicts", "Contradicts", "citation"),
    ("inspired_by", "Inspired by", "citation"),
    ("describes", "Describes", "system"),
    ("runs", "Runs", "system"),
)


def seed_edge_type_registry(engine: Engine) -> None:
    """Populate ``asset_edge_type_definitions`` with the rows that
    migrations 0181 + 0182 + 0183 add in production."""
    with engine.begin() as conn:
        for name, display, category in _TEST_EDGE_TYPE_SEEDS:
            conn.execute(
                text(
                    "INSERT INTO asset_edge_type_definitions "
                    "(id, tenant_id, name, display_name, category, "
                    " created_at, updated_at) "
                    "VALUES (gen_random_uuid(), NULL, :name, :display, "
                    " :category, NOW(), NOW()) "
                    "ON CONFLICT (tenant_id, name) DO NOTHING"
                ),
                {"name": name, "display": display, "category": category},
            )


def install_merge_triggers(engine: Engine) -> None:
    """Install the triggers the merge relies on, as migrations 0599 and 0602 do.

    Every merge refuses to plan without the foreign-target registry triggers,
    and Main upserts adopt member rows through the adoption triggers;
    ``create_all`` builds neither.
    """
    from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
    from backend.modules.project_branches.foreign_target_triggers import (
        install_foreign_target_triggers,
    )

    with Session(engine) as session:
        install_foreign_target_triggers(session)
        install_adoption_triggers(session)
        session.commit()


__all__ = ["install_merge_triggers", "seed_edge_type_registry"]
