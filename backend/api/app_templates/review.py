"""Build the publisher's review of the selected source app."""

import uuid

from sqlmodel import Session

from backend.api.app_templates.schemas import (
    AppTemplateCard,
    PackageItem,
    PackageRequest,
    PackageReview,
)
from backend.models.projects.projects import Project
from backend.modules.app_templates.catalog import active_template, latest_version, template_card
from backend.modules.app_templates.content import read_installable, template_problems
from backend.modules.app_templates.selection import select_app, snapshot_digest


def package_review(session: Session, project: Project, body: PackageRequest) -> PackageReview:
    row = active_template(session, project.id, body.app_id)
    additional = body.additional
    if additional is None:
        additional = (
            [
                uuid.UUID(value)
                for value in latest_version(session, row).definition.get("additional", [])
            ]
            if row
            else []
        )
    selection = select_app(read_installable(session, project, body.app_id), body.app_id, additional)
    return PackageReview(
        items=[
            PackageItem(
                id=a.source_id,
                kind=a.kind,
                name=a.label,
                reason=selection.reasons.get(a.source_id),
                mentioned_in_code=a.source_id in selection.mentioned,
            )
            for a in selection.candidates
        ],
        additional=additional,
        digest=snapshot_digest(selection.template),
        problems=template_problems(session, selection.template),
        publication=AppTemplateCard.model_validate(template_card(row)) if row else None,
    )
