"""Source admission preserves visible fields without exposing denied ones."""

import uuid
from contextlib import nullcontext

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.timeseries.cohort import CohortSource
from backend.modules.ontology.timeseries.source_admission import admitted_summary_sources
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.record_admission import UngovernedSession
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.api.ontology.test_ontology_entity_property_filters import _seed_schools
from backend.tests.support.guest_access import (
    define_dimension,
    owner_role,
    restrict_entity,
    restrict_operation,
)
from backend.tests.support.protected_values import protect_property

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("restriction", ["record", "aggregate", "property", "required", "embed"])
def test_each_source_is_admitted_for_its_own_record_and_fields(
    db_session: Session,
    project: Project,
    normal_user: User,
    restriction: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second, _ = _seed_schools(db_session, project)
    refs = [
        CohortSource(uuid.uuid4(), first.id, first.id),
        CohortSource(uuid.uuid4(), second.id, first.id),
    ]
    # These synthetic refs exercise entity admission; table admission is tested
    # against published mappings through the public-app endpoint.
    from backend.modules.ontology.timeseries import source_admission

    monkeypatch.setattr(source_admission, "source_table_denials", lambda *a, **k: (set(), {}))
    keys = define_dimension(db_session, project, "source_access", ["staff"])
    if restriction == "record":
        restrict_entity(db_session, keys, second.id, "staff")
    elif restriction in {"property", "required"}:
        protect_property(db_session, keys, second.id, "state", "staff")
    else:
        restrict_operation(
            db_session,
            keys,
            "entity",
            second.id,
            restriction,
            "staff",
            property_name="state" if restriction == "embed" else None,
        )
    # Row-level security admits only people who can read the project.
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
        public_disclosure() if restriction == "embed" else nullcontext(),
    ):
        admitted, denied = admitted_summary_sources(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            sources=refs,
            property_names={"state", "enrollment"},
            required={"enrollment", "state"} if restriction == "required" else {"enrollment"},
        )
    if restriction in {"record", "aggregate", "required"}:
        assert admitted == refs[:1]
        assert denied == []
    else:
        assert admitted == refs
        assert denied == [f"{refs[1].source_ref_id}/state"]


def test_source_admission_refuses_a_privileged_session(
    db_session: Session, project: Project
) -> None:
    with owner_role(db_session), pytest.raises(UngovernedSession):
        admitted_summary_sources(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            sources=[],
            property_names={"state"},
            required={"state"},
        )
