"""OAI-PMH 2.0 harvester route."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import Response

from backend.api.oai_pmh.handlers import (
    handle_get_record,
    handle_identify,
    handle_list_metadata_formats,
    handle_list_records_or_identifiers,
    handle_list_sets,
)
from backend.api.oai_pmh.protocol import VALID_VERBS, validate_args
from backend.api.oai_pmh.responses import make_request_args, xml_response
from backend.config import settings
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.interop.oai_pmh import ERROR_BAD_VERB, OaiError, build_envelope, build_error

router = APIRouter(tags=["interop"])


@router.get("/oai")
def oai_pmh(
    request: Request,
    verb: Optional[str] = Query(default=None),
    identifier: Optional[str] = Query(default=None),
    metadataPrefix: Optional[str] = Query(default=None),
    set: Optional[str] = Query(default=None),
    from_: Optional[str] = Query(default=None, alias="from"),
    until: Optional[str] = Query(default=None),
    resumptionToken: Optional[str] = Query(default=None),
) -> Response:
    """Single public OAI-PMH endpoint."""
    if not settings.oai_pmh_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)

    raw_query = {
        "verb": verb,
        "identifier": identifier,
        "metadataPrefix": metadataPrefix,
        "set": set,
        "from": from_,
        "until": until,
        "resumptionToken": resumptionToken,
    }
    response_date = datetime.now(timezone.utc)
    request_url = str(request.url).split("?")[0]

    if verb is None or verb not in VALID_VERBS:
        truncated_verb = (verb or "")[:64]
        body = build_error(
            OaiError(
                ERROR_BAD_VERB,
                f"unknown or missing verb {truncated_verb!r}",
            )
        )
        return xml_response(
            build_envelope(
                response_date=response_date,
                request_url=request_url,
                request_args={},
                body=body,
            )
        )

    arg_error = validate_args(verb, raw_query)
    if arg_error is not None:
        return xml_response(
            build_envelope(
                response_date=response_date,
                request_url=request_url,
                request_args=make_request_args(verb, raw_query),
                body=build_error(arg_error),
            )
        )

    tenant_id = get_tenant_id()
    repo_id = request.url.hostname or "lodge"

    if verb == "Identify":
        return handle_identify(
            tenant_id=tenant_id,
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )
    if verb == "ListMetadataFormats":
        return handle_list_metadata_formats(
            identifier=identifier,
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )
    if verb == "ListSets":
        return handle_list_sets(
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )
    if verb == "GetRecord":
        return handle_get_record(
            identifier=identifier,
            metadata_prefix=metadataPrefix,
            tenant_id=tenant_id,
            repo_id=repo_id,
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )
    if verb in {"ListIdentifiers", "ListRecords"}:
        return handle_list_records_or_identifiers(
            verb=verb,
            metadata_prefix_arg=metadataPrefix,
            from_arg=from_,
            until_arg=until,
            resumption_token=resumptionToken,
            tenant_id=tenant_id,
            repo_id=repo_id,
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )

    raise HTTPException(status_code=500, detail="unhandled verb")


__all__ = ["oai_pmh", "router"]
