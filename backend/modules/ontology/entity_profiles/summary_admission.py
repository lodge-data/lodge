"""Admit every source a generated profile summary would send to a model."""

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import worker_system_access_active
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_profiles.sources import ProfileSources
from backend.modules.permissions.data_access.operation_requirements import admitted_tuple_evidence
from backend.modules.permissions.data_access.record_admission import assert_governed


def model_summary_admitted(session: Session, entity: Entity, sources: ProfileSources) -> bool:
    if worker_system_access_active():
        # A system worker holds no person's grant. Shared unrestricted inputs
        # are identical for every reader; restricted inputs need a real actor.
        # The summary also sends documents and tables, so this asks about every
        # asset of the project, not only its graph records.
        return not session.scalar(
            text("SELECT lodge_project_has_access_tuples(:project)"), {"project": entity.project_id}
        )
    assert_governed(session)
    inputs = {(AssetKind.ENTITY, entity.id)}
    try:
        inputs.update((AssetKind(row.source_kind), row.source_id) for row in sources.property_rows)
        inputs.update((AssetKind.DATATABLE, row.datatable_id) for row in sources.tabular_rows)
        inputs.update((AssetKind.DOCUMENT, row.document_id) for row in sources.document_rows)
        inputs.update(
            (AssetKind(row.source_asset_kind), row.source_asset_id) for row in sources.source_rows
        )
    except ValueError:
        return False
    try:
        with session.begin_nested():
            for kind, identifier in sorted(inputs, key=lambda item: (item[0].value, str(item[1]))):
                admitted_tuple_evidence(session, entity.project_id, kind, identifier, "agent")
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) != "42501":
            raise
        return False
    return True
