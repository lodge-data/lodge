"""Owner type changes: other projects that use a type must be listed and acknowledged."""

from __future__ import annotations

from fastapi import HTTPException, status

from backend.modules.ontology.foreign_inbound import (
    ForeignLinksError,
    TypeDependentsError,
)

ACKNOWLEDGE_DESCRIPTION = (
    "Set to true to proceed although relationship types or mappings of other projects "
    "use this type. A request without it is refused with the list of dependents."
)


def dependents_conflict(exc: TypeDependentsError) -> HTTPException:
    """The 409 that lists the other projects' relationship types and mappings."""

    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "message": str(exc),
            "dependents": [item.to_payload() for item in exc.dependents],
        },
    )


def links_conflict(exc: ForeignLinksError) -> HTTPException:
    """The 409 that lists each project linking to the one being changed, with its counts."""

    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "message": str(exc),
            "linking_projects": [
                {
                    "project_id": str(item.project_id) if item.project_id else None,
                    "project_name": item.project_name,
                    "links": item.links,
                    "relationship_types": item.relationship_types,
                    "mappings": item.mappings,
                }
                for item in exc.links
            ],
        },
    )
