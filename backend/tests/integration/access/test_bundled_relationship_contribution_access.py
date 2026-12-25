"""A bundled relationship's contribution reads as it did before cross-project links.

Bundled relationships never reach another project, so their contributions are not
held back by the slot's access: a reader of the project sees both, as at 0837. The
slot's relationship itself stays governed by its own access.
"""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.tests.integration.access.test_bundled_relationship_access import (
    SIGNED_BY,
    Source,
    _athlete_rules,
    _athletes,
    _entity,
    _run,
)
from backend.tests.support.data_access import access_fixture as access_fixture


def test_bundled_contributions_read_as_before_cross_project_links(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        first, second = _athletes(session, f)
        team = _entity(f, "team", "Team")
        session.add(team)
        session.flush()
        source = Source(session, f)
        shown, hidden = uuid.uuid4(), uuid.uuid4()
        source.bundle(session, team.id, [(shown, first.id), (hidden, second.id)])
        for relationship_id, target in ((shown, first.id), (hidden, second.id)):
            session.add(
                OntologyRelationshipContribution(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    source_asset_kind="datatable",
                    source_asset_id=source.table.id,
                    contribution_key=str(uuid.uuid4()),
                    relationship_type=SIGNED_BY,
                    from_entity_id=team.id,
                    to_entity_id=target,
                    relationship_id=relationship_id,
                )
            )
        _athlete_rules(session, f)
        session.commit()
    _run(owner_engine)

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        visible = set(
            session.scalars(
                text(
                    "SELECT relationship_id FROM ontology_relationship_contributions "
                    "WHERE project_id=:project"
                ),
                {"project": f.project},
            )
        )
    assert visible == {shown, hidden}
