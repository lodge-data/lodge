"""A sports agency project where some people see every field of a record and
others see the record without its protected fields.

Athletes are records of type ``athlete_record``. A manager person is linked to
the athletes they ``manages``: Morgan manages Avery, Devon manages Blake. A
brand partner organization is ``party_to`` a deal, and the deal is
``deal_for_athlete`` one athlete. Front Desk is a
project role.

Two scope dimensions express "who opens the record" and "who opens its
protected fields" separately, so a key in one never satisfies the other:

- ``athlete`` (the fixture's dimension) decides who opens an athlete record:
  the athlete's own key or the constant ``front_desk`` key.
- ``athlete_profile`` decides who reads the protected fields ``billing_rate`` and
  ``contract_terms`` of each athlete, and ``fee_split`` of each deal link:
  only the athlete's own key.

Managers receive both keys of each athlete they manage. Front Desk
receives ``front_desk``. A partner receives the ``athlete`` key of every
athlete reachable through a deal they are party to, and no profile key.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.property_values.service import (
    sync_entity_property_values,
    sync_relationship_property_values,
)
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    AlternativeValues,
    ClassificationRule,
    ClassificationScope,
    ConstantValues,
    FieldValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RecordIdentity,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
    ScopeOption,
)
from backend.tests.support.data_access import AccessFixture

PROTECTED_ATHLETE_FIELDS = frozenset({"billing_rate", "contract_terms", "residence"})
PROTECTED_LINK_FIELDS = frozenset({"fee_split"})


@dataclass
class FieldAccessWorld:
    fixture: AccessFixture
    profile_dimension: uuid.UUID
    brand_role: uuid.UUID
    manager: AccessPrincipal
    deal_athlete_manager: AccessPrincipal
    brand_member: AccessPrincipal
    partner: AccessPrincipal
    outsider: AccessPrincipal
    athletes: dict[str, uuid.UUID]
    deal_link: uuid.UUID
    manages_link: uuid.UUID
    rule_ids: dict[str, uuid.UUID]


def _athlete(f: AccessFixture, name: str, fee: int, sport: str) -> Entity:
    return Entity(
        project_id=f.project,
        tenant_id=f.tenant,
        entity_type="athlete_record",
        canonical_name=name,
        properties={
            "sport": sport,
            "billing_rate": fee,
            "contract_terms": f"{name} terms through 2028",
            "residence": f"POINT({fee / 10_000} 40)",
            "training_base": "POINT(-87.6 41.9)",
        },
    )


def _user(session: Session, f: AccessFixture, name: str) -> User:
    user = User(
        tenant_id=f.tenant,
        email=f"{uuid.uuid4().hex}@example.test",
        display_name=name,
        is_active=True,
    )
    session.add(user)
    session.flush()
    return user


def _member(session: Session, f: AccessFixture, user: User, role_id: uuid.UUID) -> None:
    session.execute(
        text(
            "INSERT INTO project_members(id, tenant_id, project_id, user_id, role_id) "
            "VALUES (:id, :t, :p, :u, :r)"
        ),
        {"id": uuid.uuid4(), "t": f.tenant, "p": f.project, "u": user.id, "r": role_id},
    )


def _link(session: Session, f: AccessFixture, user: User, entity_id: uuid.UUID) -> None:
    session.execute(
        text(
            "INSERT INTO access_principal_links(tenant_id, project_id, principal_kind, "
            "principal_id, entity_id) VALUES (:t, :p, 'user', :u, :e)"
        ),
        {"t": f.tenant, "p": f.project, "u": str(user.id), "e": entity_id},
    )


def _place(session: Session, f: AccessFixture, athlete: Entity, field: str) -> None:
    """A map placement read from one of the athlete's fields, as the geo writer records it."""
    session.execute(
        text(
            "INSERT INTO entity_geo_positions(id, created_at, updated_at, tenant_id, project_id, "
            "entity_id, binding_kind, placement_status, lon, lat, min_lon, min_lat, "
            "max_lon, max_lat, source_property_names) "
            "VALUES (gen_random_uuid(), now(), now(), :t, :p, :e, "
            "'geometry', 'placed', 0, 0, 0, 0, 0, 0, "
            "jsonb_build_object('geometry', CAST(:field AS text)))"
        ),
        {"t": f.tenant, "p": f.project, "e": athlete.id, "field": field},
    )


def _approve_inputs(session: Session, f: AccessFixture, rule_id: uuid.UUID) -> None:
    """Approve the rule's existing input population, as an administrator would."""
    approval = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO access_input_approvals(id,tenant_id,project_id,rule_id,rule_version,"
            "actor_id,source_kind) SELECT :id,tenant_id,project_id,id,version,:u,'existing' "
            "FROM access_rules WHERE id=:r"
        ),
        {"id": approval, "r": rule_id, "u": f.principal.principal_id},
    )
    session.execute(
        text(
            "INSERT INTO access_work(tenant_id,project_id,kind,payload,requested_by) "
            "VALUES(:t,:p,'input_approve',jsonb_build_object('approval_id',CAST(:id AS text)),:u)"
        ),
        {"t": f.tenant, "p": f.project, "id": approval, "u": f.principal.principal_id},
    )


def field_access_rules(
    f: AccessFixture, profile_dimension: uuid.UUID, brand_role: uuid.UUID
) -> dict[str, ClassificationRule | GrantRule]:
    """The rules an administrator writes for the scenario, by name."""
    athletes = RecordSelector(
        asset_kinds=frozenset({AssetKind.ENTITY}), entity_types=frozenset({"athlete_record"})
    )
    deal_links = RecordSelector(
        asset_kinds=frozenset({AssetKind.RELATIONSHIP}),
        entity_types=frozenset({"deal_for_athlete"}),
    )
    managed = RelatedValues(
        path=(RelationshipStep(relationship_type="manages", direction="outgoing"),),
        value=RecordIdentity(),
    )
    through_deal = RelatedValues(
        path=(
            RelationshipStep(relationship_type="party_to", direction="outgoing"),
            RelationshipStep(relationship_type="deal_for_athlete", direction="outgoing"),
        ),
        value=RecordIdentity(),
    )
    return {
        "Athlete records": ClassificationRule(
            selector=athletes,
            scopes=(
                ClassificationScope(
                    dimension_id=f.dimension,
                    values=AlternativeValues(
                        any_of=(
                            ScopeOption(all_of=(RecordIdentity(),)),
                            ScopeOption(all_of=(ConstantValues(values=("front_desk",)),)),
                        )
                    ),
                ),
            ),
        ),
        "Athlete private fields": ClassificationRule(
            selector=athletes,
            scopes=(ClassificationScope(dimension_id=profile_dimension, values=RecordIdentity()),),
            properties=PROTECTED_ATHLETE_FIELDS,
        ),
        "Deal fee split": ClassificationRule(
            selector=deal_links,
            scopes=(
                ClassificationScope(
                    dimension_id=profile_dimension, values=FieldValues(path=("to_entity_id",))
                ),
            ),
            properties=PROTECTED_LINK_FIELDS,
        ),
        "Managers see their athletes": GrantRule(
            selector=PrincipalSelector(source="linked_entity"),
            scopes=(
                GrantScope(dimension_id=f.dimension, values=managed),
                GrantScope(dimension_id=profile_dimension, values=managed),
            ),
        ),
        "Front Desk see all athletes": GrantRule(
            selector=PrincipalSelector(source="role", selector_id=brand_role),
            scopes=(
                GrantScope(dimension_id=f.dimension, values=ConstantValues(values=("front_desk",))),
            ),
        ),
        "Partners see their deal athletes": GrantRule(
            selector=PrincipalSelector(source="linked_entity"),
            scopes=(GrantScope(dimension_id=f.dimension, values=through_deal),),
        ),
    }


def build_field_access_world(owner_engine: Engine, f: AccessFixture) -> FieldAccessWorld:
    profile_dimension = uuid.uuid4()
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                "VALUES (:id, :t, :p, 'scope', 'athlete_profile', 'Athlete profile')"
            ),
            {"id": profile_dimension, "t": f.tenant, "p": f.project},
        )
        for dimension in (f.dimension, profile_dimension):
            session.execute(
                text(
                    "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                    "holder_kind,holder_id,may_grant,may_assign,may_remove) "
                    "VALUES (:t,:p,:d,'user',:u,true,true,true) ON CONFLICT DO NOTHING"
                ),
                {"t": f.tenant, "p": f.project, "d": dimension, "u": f.principal.principal_id},
            )
        for name, value_type in (
            ("sport", "string"),
            ("billing_rate", "number"),
            ("contract_terms", "string"),
            ("residence", "string"),
            ("training_base", "string"),
            ("fee_split", "number"),
            ("deliverables", "string"),
        ):
            session.add(
                OntologyPropertyDefinition(
                    tenant_id=f.tenant, project_id=f.project, name=name, value_type=value_type
                )
            )
        brand_role = RoleDefinition(
            tenant_id=f.tenant,
            project_id=f.project,
            key=f"brand_partnerships_{uuid.uuid4().hex[:8]}",
            name="Front Desk",
            capabilities=["project.read", "ontology.data.read"],
            grants_project_read=True,
        )
        session.add(brand_role)
        session.flush()
        a1 = _athlete(f, "Avery Stone", 120_000, "basketball")
        a2 = _athlete(f, "Blake Rivers", 90_000, "soccer")
        a3 = _athlete(f, "Casey Moore", 45_000, "tennis")
        manager_person = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Morgan"
        )
        second_manager_person = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Devon"
        )
        partner_org = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="organization",
            canonical_name="Northwind Apparel",
        )
        deal = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="deal",
            canonical_name="Northwind x Blake",
        )
        session.add_all([a1, a2, a3, manager_person, second_manager_person, partner_org, deal])
        session.flush()
        manages = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=manager_person.id,
            to_entity_id=a1.id,
            relationship_type="manages",
        )
        party = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=partner_org.id,
            to_entity_id=deal.id,
            relationship_type="party_to",
        )
        deal_for = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=deal.id,
            to_entity_id=a2.id,
            relationship_type="deal_for_athlete",
            properties={"fee_split": 0.15, "deliverables": "4 posts"},
        )
        manages_deal_athlete = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=second_manager_person.id,
            to_entity_id=a2.id,
            relationship_type="manages",
        )
        session.add_all([manages, manages_deal_athlete, party, deal_for])
        manager = _user(session, f, "Morgan Manager")
        deal_athlete_manager = _user(session, f, "Devon Manager")
        brand_member = _user(session, f, "Bri Brand")
        partner = _user(session, f, "Pat Partner")
        outsider = _user(session, f, "Olive Outsider")
        for user in (manager, deal_athlete_manager, brand_member, partner, outsider):
            role = brand_role.id if user is brand_member else _viewer_role(session, f)
            _member(session, f, user, role)
        session.flush()
        for athlete in (a1, a2, a3):
            sync_entity_property_values(session, athlete)
        # Avery and Casey are mapped at their residence, Blake at a public training base.
        _place(session, f, a1, "residence")
        _place(session, f, a2, "training_base")
        _place(session, f, a3, "residence")
        sync_relationship_property_values(session, deal_for)
        _link(session, f, manager, manager_person.id)
        _link(session, f, deal_athlete_manager, second_manager_person.id)
        _link(session, f, partner, partner_org.id)
        actor = Actor(user_id=uuid.UUID(f.principal.principal_id), administrator=True)
        rule_ids: dict[str, uuid.UUID] = {}
        for name, rule in field_access_rules(f, profile_dimension, brand_role.id).items():
            stored = create_rule(session, f.project, actor, name=name, rule=rule)
            _approve_inputs(session, f, stored.id)
            rule_ids[name] = stored.id
        session.commit()
        world = FieldAccessWorld(
            fixture=f,
            profile_dimension=profile_dimension,
            brand_role=brand_role.id,
            manager=AccessPrincipal("user", str(manager.id)),
            deal_athlete_manager=AccessPrincipal("user", str(deal_athlete_manager.id)),
            brand_member=AccessPrincipal("user", str(brand_member.id)),
            partner=AccessPrincipal("user", str(partner.id)),
            outsider=AccessPrincipal("user", str(outsider.id)),
            athletes={a.canonical_name: a.id for a in (a1, a2, a3)},
            deal_link=deal_for.id,
            manages_link=manages.id,
            rule_ids=rule_ids,
        )
    drain(lambda: Session(owner_engine))
    return world


def _viewer_role(session: Session, f: AccessFixture) -> uuid.UUID:
    from backend.modules.permissions.role_definitions import get_builtin_role, seed_builtin_roles

    viewer = get_builtin_role(session, "viewer", tenant_id=f.tenant)
    if viewer is None:
        seed_builtin_roles(session, tenant_id=f.tenant)
        viewer = get_builtin_role(session, "viewer", tenant_id=f.tenant)
    assert viewer is not None
    return viewer.id


def remove_field_access_world(owner_engine: Engine, world: FieldAccessWorld) -> None:
    f = world.fixture
    with owner_engine.begin() as connection:
        for statement in (
            "DELETE FROM access_input_approvals WHERE project_id=:p",
            "DELETE FROM project_members WHERE project_id=:p",
            "DELETE FROM role_definitions WHERE project_id=:p",
        ):
            connection.execute(text(statement), {"p": f.project})


@contextmanager
def as_principal(
    engine: Engine, world: FieldAccessWorld, who: AccessPrincipal
) -> Iterator[Session]:
    with (
        tenant_scope(world.fixture.tenant),
        principal_scope(who),
        Session(engine) as session,
    ):
        yield session
