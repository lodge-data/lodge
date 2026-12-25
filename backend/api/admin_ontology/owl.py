"""Admin endpoints for OWL/RDF import + export of a project
ontology registry.

Routes:

  GET  /admin/ontology/owl/export
       Streams the selected project's registry serialized as Turtle by default;
       ``?format=turtle|rdfxml|json-ld`` selects the wire format.
       Content-Type is set per-format so a browser save-as gives
       the right extension hint.

  POST /admin/ontology/owl/import
       Body: {"format": "turtle"|..., "data": "<serialized>",
              "conflict_policy": "skip"|"error"}.
       Idempotent under ``skip`` (re-importing the same graph is a
       no-op). Returns an :class:`ImportReport`.

  POST /admin/ontology/owl/import-file
       Multipart upload equivalent of the JSON import route. This is the
       primary operator path for real RDF files.

Project scope: callers must choose a project. Admins cannot
read/write another project's ontology even if they hand-edit the
export's IRIs; the importer keys on local names and writes under
the selected ``project_id``.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from rdflib import Graph

from backend.api.admin_entity.type_dependents import (
    ACKNOWLEDGE_DESCRIPTION,
    dependents_conflict,
)
from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.ontology import (
    CONFLICT_POLICIES,
    CONFLICT_SKIP,
    DuplicateNameError,
    ImportReport,
    OwlImportError,
    UnknownConflictPolicyError,
    build_graph,
    parse_graph,
)
from backend.modules.ontology.foreign_inbound import TypeDependentsError

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/ontology/owl",
    tags=["admin", "ontology"],
)


# Wire-format → (rdflib serialization name, MIME type).
# Keep this list narrow: every entry must round-trip cleanly
# through rdflib + be useful to a downstream tool that researchers
# actually run. ``rdfxml`` ONLY exists on the export side — see
# :data:`_IMPORT_FORMATS` for the import allowlist + rationale.
_FORMATS: dict[str, tuple[str, str]] = {
    "turtle": ("turtle", "text/turtle"),
    "rdfxml": ("xml", "application/rdf+xml"),
    "json-ld": ("json-ld", "application/ld+json"),
    "n-triples": ("nt", "application/n-triples"),
}

# Import-only allowlist. RDF/XML is intentionally excluded from
# imports because rdflib's RDF/XML parser delegates to xml.etree
# (or, if installed, lxml — which by default resolves external
# entities). Allowing RDF/XML uploads opens an XXE attack surface
# we have no clean way to defuse without forking the parser.
# Researchers who only have an RDF/XML file can run
# ``rapper -i rdfxml -o turtle <file>`` once at the CLI; the
# import path stays on the non-XML formats.
_IMPORT_FORMATS: dict[str, tuple[str, str]] = {k: v for k, v in _FORMATS.items() if k != "rdfxml"}

# Cap import payloads at 100 MiB. This is large enough for real project
# ontologies while still bounding rdflib parse memory on the API worker.
_MAX_IMPORT_BYTES = 100 * 1024 * 1024


class OwlImportRequest(BaseModel):
    project_id: uuid.UUID
    format: str = Field(
        description=f"One of {sorted(_IMPORT_FORMATS)!r}.",
    )
    data: str = Field(
        max_length=_MAX_IMPORT_BYTES,
        description="Serialized RDF document.",
    )
    conflict_policy: str = Field(
        default=CONFLICT_SKIP,
        description=f"One of {sorted(CONFLICT_POLICIES)!r}.",
    )
    acknowledge_dependents: bool = Field(
        default=False,
        description=ACKNOWLEDGE_DESCRIPTION,
    )


class OwlImportResponse(BaseModel):
    types_created: list[str]
    types_skipped: list[str]
    relationships_created: list[str]
    relationships_skipped: list[str]
    warnings: list[str]


def _report_to_response(report: ImportReport) -> OwlImportResponse:
    return OwlImportResponse(
        types_created=report.types_created,
        types_skipped=report.types_skipped,
        relationships_created=report.relationships_created,
        relationships_skipped=report.relationships_skipped,
        warnings=report.warnings,
    )


def _validate_import_options(format: str, conflict_policy: str) -> str:
    if format not in _IMPORT_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(f"format {format!r} must be one of {sorted(_IMPORT_FORMATS)!r}"),
        )
    if conflict_policy not in CONFLICT_POLICIES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"conflict_policy {conflict_policy!r} must be one of {sorted(CONFLICT_POLICIES)!r}"
            ),
        )
    return _IMPORT_FORMATS[format][0]


def _decode_import_bytes(data: bytes) -> str:
    if len(data) > _MAX_IMPORT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"payload exceeds {_MAX_IMPORT_BYTES} bytes",
        )
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="RDF document must be UTF-8 text",
        ) from exc


def _parse_rdf_document(*, data: str, format: str, rdflib_format: str) -> Graph:
    graph = Graph()
    try:
        graph.parse(data=data, format=rdflib_format)
    except Exception as exc:
        # rdflib raises a soup of types depending on format
        # (ParseError, BadSyntax, json.JSONDecodeError, ...). Map
        # any of them to 422 with a generic message — the
        # exception's str() can include filesystem paths from
        # the rdflib install, which is information leak.
        # Surface details to operators via logging only.
        logger.warning(
            "owl import parse failed: format=%s err=%s: %s",
            format,
            type(exc).__name__,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"could not parse {format} document",
        ) from exc
    return graph


def _import_graph(
    *,
    project_id: uuid.UUID,
    graph: Graph,
    conflict_policy: str,
    acknowledge_dependents: bool,
    user: AuthUser,
) -> OwlImportResponse:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        project = verify_project_access(
            session, project_id, user, capability="ontology.schema.read"
        )
        try:
            report = parse_graph(
                session,
                tenant_id=tenant_id,
                project_id=project.id,
                graph=graph,
                conflict_policy=conflict_policy,
                created_by=actor_id,
                acknowledge_dependents=acknowledge_dependents,
            )
        except TypeDependentsError as exc:
            session.rollback()
            raise dependents_conflict(exc) from exc
        except UnknownConflictPolicyError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except DuplicateNameError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except OwlImportError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
        return _report_to_response(report)


@router.get("/export")
def export_owl(
    project_id: uuid.UUID = Query(),
    format: str = Query(default="turtle"),
    include_deprecated: bool = Query(default=True),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Serialize the selected project's ontology registry to the
    requested RDF format and return it as a binary stream.

    Defaults to Turtle because it's the most readable + the format
    Protégé reads with no configuration. JSON-LD is also offered
    for downstream tools that prefer JSON over RDF.
    """
    if format not in _FORMATS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"format {format!r} must be one of {sorted(_FORMATS)!r}",
        )
    rdflib_format, content_type = _FORMATS[format]
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(
            session, project_id, user, required_capability="ontology.schema.read"
        )
        project = verify_project_access(session, project_id, user)
        graph = build_graph(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            include_deprecated=include_deprecated,
        )
    body = graph.serialize(format=rdflib_format)
    if isinstance(body, str):
        body_bytes = body.encode("utf-8")
    else:
        body_bytes = bytes(body)
    return Response(content=body_bytes, media_type=content_type)


@router.post("/import", response_model=OwlImportResponse)
def import_owl(
    body: OwlImportRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> OwlImportResponse:
    """Parse the supplied RDF document and create matching entity
    + relationship type definitions for the caller's tenant.

    Conflict policy (``skip`` default) lets re-imports of the same
    document land cleanly without operator intervention. ``error``
    aborts the whole import on the first collision — useful when
    the caller is restoring from a known-good snapshot and any
    drift means something is wrong.
    """
    rdflib_format = _validate_import_options(body.format, body.conflict_policy)
    data = _decode_import_bytes(body.data.encode("utf-8"))
    graph = _parse_rdf_document(
        data=data,
        format=body.format,
        rdflib_format=rdflib_format,
    )
    return _import_graph(
        project_id=body.project_id,
        graph=graph,
        conflict_policy=body.conflict_policy,
        acknowledge_dependents=body.acknowledge_dependents,
        user=user,
    )


@router.post("/import-file", response_model=OwlImportResponse)
def import_owl_file(
    project_id: uuid.UUID = Form(...),
    format: str = Form(...),
    conflict_policy: str = Form(default=CONFLICT_SKIP),
    acknowledge_dependents: bool = Form(default=False, description=ACKNOWLEDGE_DESCRIPTION),
    file: UploadFile = File(...),
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> OwlImportResponse:
    """Import an uploaded RDF document into the selected project's
    ontology registry.

    This is the operator-first path for real ontology files. The JSON route is
    retained for automation and small pasted snippets.
    """
    rdflib_format = _validate_import_options(format, conflict_policy)
    # Sync handler (threadpool): read the spooled upload directly instead of
    # the awaitable UploadFile.read, which was the only await on the admin
    # ontology surface.
    raw = file.file.read(_MAX_IMPORT_BYTES + 1)
    data = _decode_import_bytes(raw)
    graph = _parse_rdf_document(data=data, format=format, rdflib_format=rdflib_format)
    return _import_graph(
        project_id=project_id,
        graph=graph,
        conflict_policy=conflict_policy,
        acknowledge_dependents=acknowledge_dependents,
        user=user,
    )


__all__ = ["router"]
