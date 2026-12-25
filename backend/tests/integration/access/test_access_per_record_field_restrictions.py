"""Per-record field restrictions: who opens a record and who reads its protected fields.

A manager reads every field of the athletes they manage
and nothing of anyone else; Front Desk opens every athlete without the
protected fields; an outside partner opens only the athlete their deal names,
also without the protected fields. Everything is read as each person through
the database policies, so these are the rows every reader is built on.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.field_access_world import (
    PROTECTED_ATHLETE_FIELDS,
    FieldAccessWorld,
    as_principal,
    build_field_access_world,
    remove_field_access_world,
)


@pytest.fixture
def world(owner_engine, access_fixture) -> Iterator[FieldAccessWorld]:
    built = build_field_access_world(owner_engine, access_fixture)
    yield built
    remove_field_access_world(owner_engine, built)


def _athletes(engine, world: FieldAccessWorld, who: AccessPrincipal) -> dict[str, dict]:
    """Each athlete the person opens, with the properties they can read."""
    with as_principal(engine, world, who) as session:
        rows = session.execute(
            text(
                "SELECT canonical_name, lodge_readable_properties('entity', id, properties) "
                "FROM entities WHERE project_id=:p AND entity_type='athlete_record'"
            ),
            {"p": world.fixture.project},
        ).all()
    return {name: dict(properties or {}) for name, properties in rows}


def _deal_link(engine, world: FieldAccessWorld, who: AccessPrincipal) -> dict | None:
    with as_principal(engine, world, who) as session:
        return session.execute(
            text(
                "SELECT lodge_readable_properties('relationship', id, properties) "
                "FROM entity_relationships WHERE id=:id"
            ),
            {"id": world.deal_link},
        ).scalar()


def test_manager_reads_every_field_of_their_athlete_only(engine, world):
    seen = _athletes(engine, world, world.manager)

    assert set(seen) == {"Avery Stone"}
    assert seen["Avery Stone"] == {
        "sport": "basketball",
        "billing_rate": 120_000,
        "contract_terms": "Avery Stone terms through 2028",
        "residence": "POINT(12.0 40)",
        "training_base": "POINT(-87.6 41.9)",
    }


def test_brand_partnerships_open_every_athlete_without_protected_fields(engine, world):
    seen = _athletes(engine, world, world.brand_member)

    assert set(seen) == {"Avery Stone", "Blake Rivers", "Casey Moore"}
    for properties in seen.values():
        assert PROTECTED_ATHLETE_FIELDS.isdisjoint(properties)
        assert "sport" in properties


def test_partner_opens_only_the_deal_athlete_without_protected_fields(engine, world):
    seen = _athletes(engine, world, world.partner)

    assert seen == {"Blake Rivers": {"sport": "soccer", "training_base": "POINT(-87.6 41.9)"}}


def test_a_member_with_no_matching_grant_opens_no_athlete(engine, world):
    assert _athletes(engine, world, world.outsider) == {}


def test_raw_record_rows_never_carry_protected_values(engine, world):
    """Readers that skip the rejoin still cannot see a protected value."""
    for who in (world.manager, world.brand_member, world.partner):
        with as_principal(engine, world, who) as session:
            raw = session.execute(
                text(
                    "SELECT properties FROM entities WHERE project_id=:p "
                    "AND entity_type='athlete_record'"
                ),
                {"p": world.fixture.project},
            ).scalars()
            for properties in raw:
                assert PROTECTED_ATHLETE_FIELDS.isdisjoint(properties or {})


def test_relationship_field_follows_the_athlete_it_names(engine, world):
    """The deal's fee split is readable only by the named athlete's managers."""
    assert _deal_link(engine, world, world.manager) is None, "a link needs both ends"
    for who in (world.partner, world.brand_member):
        assert _deal_link(engine, world, who) == {"deliverables": "4 posts"}
        with as_principal(engine, world, who) as session:
            hidden = session.execute(
                text("SELECT count(*) FROM entity_restricted_properties WHERE relationship_id=:id"),
                {"id": world.deal_link},
            ).scalar_one()
        assert hidden == 0
    assert _deal_link(engine, world, world.deal_athlete_manager) == {
        "deliverables": "4 posts",
        "fee_split": 0.15,
    }


def test_protected_values_cannot_be_inferred_by_filtering_or_counting(engine, world):
    """A filter or aggregate over a protected field sees nothing to filter on."""
    probes = {
        "filter": (
            "SELECT count(*) FROM entities WHERE project_id=:p AND entity_type='athlete_record' "
            "AND (properties->>'billing_rate')::int > 100000"
        ),
        "readable filter": (
            "SELECT count(*) FROM entities WHERE project_id=:p AND entity_type='athlete_record' "
            "AND (lodge_readable_properties('entity', id, properties)->>'billing_rate')::int > 0"
        ),
        "restricted table": (
            "SELECT count(*) FROM entity_restricted_properties WHERE project_id=:p "
            "AND property_name = ANY(ARRAY['billing_rate','contract_terms'])"
        ),
        "aggregate": (
            "SELECT coalesce(sum((value #>> '{}')::numeric), 0) FROM entity_restricted_properties "
            "WHERE project_id=:p AND property_name='billing_rate'"
        ),
    }
    for who in (world.brand_member, world.partner, world.outsider):
        with as_principal(engine, world, who) as session:
            for label, sql in probes.items():
                result = session.execute(text(sql), {"p": world.fixture.project}).scalar_one()
                assert result == 0, f"{label} revealed a protected value"
    with as_principal(engine, world, world.manager) as session:
        assert (
            session.execute(
                text(probes["restricted table"]), {"p": world.fixture.project}
            ).scalar_one()
        ) == 2, "the manager reads exactly their athlete's fee and terms"
        assert (
            session.execute(text(probes["aggregate"]), {"p": world.fixture.project}).scalar_one()
            == 120_000
        )


def test_unlinking_the_manager_withdraws_the_fields_and_the_record(engine, owner_engine, world):
    from backend.modules.permissions.data_access.governance_worker import drain
    from backend.tests.integration.access.test_access_rules_engine import _authorized_input

    f = world.fixture
    with Session(owner_engine) as session:
        with _authorized_input(session, f, "relationship", world.manages_link):
            session.execute(
                text("DELETE FROM entity_relationships WHERE id=:id"), {"id": world.manages_link}
            )
        session.commit()
    drain(lambda: Session(owner_engine))

    assert _athletes(engine, world, world.manager) == {}


def test_brand_partnerships_member_keeps_records_but_never_gains_fields(
    engine, owner_engine, world
):
    """Linking a Front Desk member to a deal opens no protected field."""
    from backend.modules.permissions.data_access.governance_worker import drain

    f = world.fixture
    with Session(owner_engine) as session:
        partner_org = session.execute(
            text("SELECT id FROM entities WHERE project_id=:p AND entity_type='organization'"),
            {"p": f.project},
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO access_principal_links(tenant_id, project_id, principal_kind, "
                "principal_id, entity_id) VALUES (:t, :p, 'user', :u, :e)"
            ),
            {
                "t": f.tenant,
                "p": f.project,
                "u": world.brand_member.principal_id,
                "e": partner_org,
            },
        )
        session.commit()
    drain(lambda: Session(owner_engine))

    seen = _athletes(engine, world, world.brand_member)
    assert len(seen) == 3
    assert all(PROTECTED_ATHLETE_FIELDS.isdisjoint(values) for values in seen.values())


def _typed_values(engine, world: FieldAccessWorld, who: AccessPrincipal) -> set[tuple[str, str]]:
    """The (athlete, property) rows of the typed index the person can read."""
    with as_principal(engine, world, who) as session:
        rows = session.execute(
            text(
                "SELECT e.canonical_name, v.property_name FROM ontology_property_values v "
                "JOIN entities e ON e.id = v.entity_id WHERE v.project_id=:p "
                "AND e.entity_type='athlete_record'"
            ),
            {"p": world.fixture.project},
        ).all()
    return {(name, prop) for name, prop in rows}


def test_typed_values_hide_only_the_protected_fields(engine, world):
    """Filters, sorts and value menus read these rows: public fields stay usable."""
    brand = _typed_values(engine, world, world.brand_member)
    assert {(name, "sport") for name in world.athletes} <= brand
    assert all(prop not in PROTECTED_ATHLETE_FIELDS for _, prop in brand)
    manager = _typed_values(engine, world, world.manager)
    assert ("Avery Stone", "billing_rate") in manager
    assert ("Blake Rivers", "billing_rate") not in manager


def test_partners_find_athletes_by_name_and_see_public_placements(engine, world):
    with as_principal(engine, world, world.partner) as session:
        names = set(
            session.execute(
                text(
                    "SELECT search_text FROM entity_search_terms WHERE project_id=:p "
                    "AND term_kind='canonical'"
                ),
                {"p": world.fixture.project},
            ).scalars()
        )
        placed = set(
            session.execute(
                text("SELECT entity_id FROM entity_geo_positions WHERE project_id=:p"),
                {"p": world.fixture.project},
            ).scalars()
        )
    assert "Blake Rivers" in names
    assert world.athletes["Blake Rivers"] in placed, "placed from a public field"
    with as_principal(engine, world, world.brand_member) as session:
        placed = set(
            session.execute(
                text("SELECT entity_id FROM entity_geo_positions WHERE project_id=:p"),
                {"p": world.fixture.project},
            ).scalars()
        )
    assert placed & set(world.athletes.values()) == {world.athletes["Blake Rivers"]}, (
        "a placement read from a protected residence is withheld"
    )
    with as_principal(engine, world, world.manager) as session:
        assert world.athletes["Avery Stone"] in set(
            session.execute(
                text("SELECT entity_id FROM entity_geo_positions WHERE project_id=:p"),
                {"p": world.fixture.project},
            ).scalars()
        )


def test_resyncing_typed_values_keeps_a_cleared_readers_protected_rows(engine, owner_engine, world):
    """A rebuild from the public JSON alone used to drop every protected row."""
    from backend.models.knowledge.entities import Entity
    from backend.modules.ontology.property_values.service import (
        sync_entity_property_values,
        sync_property_values_for_entity_ids,
    )

    f = world.fixture
    avery = world.athletes["Avery Stone"]
    with as_principal(engine, world, world.manager) as session:
        sync_entity_property_values(session, session.get(Entity, avery))
        session.commit()
    with as_principal(engine, world, world.brand_member) as session:
        sync_entity_property_values(session, session.get(Entity, avery))
        session.commit()
    with Session(owner_engine) as session:
        sync_property_values_for_entity_ids(
            session, tenant_id=f.tenant, project_id=f.project, entity_ids=[avery]
        )
        session.commit()
        stored = set(
            session.execute(
                text("SELECT property_name FROM ontology_property_values WHERE entity_id=:id"),
                {"id": avery},
            ).scalars()
        )
    assert PROTECTED_ATHLETE_FIELDS <= stored
    assert ("Avery Stone", "billing_rate") in _typed_values(engine, world, world.manager)


def test_clearing_a_protected_value_needs_the_field(engine, owner_engine, world):
    from sqlalchemy.exc import DBAPIError

    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access.property_values import clear_protected_values

    avery = world.athletes["Avery Stone"]
    with as_principal(engine, world, world.brand_member) as session:
        with pytest.raises(DBAPIError, match="not permitted to change this property"):
            clear_protected_values(session, AssetKind.ENTITY, avery, ["billing_rate"])
    with as_principal(engine, world, world.manager) as session:
        assert clear_protected_values(session, AssetKind.ENTITY, avery, ["billing_rate"]) == 1
        session.commit()
    seen = _athletes(engine, world, world.manager)["Avery Stone"]
    assert "billing_rate" not in seen and "contract_terms" in seen
