"""Verb handlers for the OAI-PMH route."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi.responses import Response

from backend.api.deps import get_session
from backend.api.oai_pmh.responses import earliest_datestamp, make_request_args, xml_response
from backend.config import settings
from backend.models.publishing import PublishedDataset
from backend.modules.interop.oai_pmh import (
    DC_METADATA_PREFIX,
    ERROR_BAD_ARGUMENT,
    ERROR_BAD_RESUMPTION_TOKEN,
    ERROR_CANNOT_DISSEMINATE_FORMAT,
    ERROR_ID_DOES_NOT_EXIST,
    ERROR_NO_RECORDS_MATCH,
    OaiError,
    build_envelope,
    build_error,
    build_identify,
    build_list_metadata_formats,
    build_list_sets,
    build_record,
    build_record_header,
    build_resumption_token_element,
    decode_resumption_token,
    encode_resumption_token,
    fetch_publications,
    make_identifier,
    parse_identifier,
    parse_oai_datetime,
)


def handle_identify(
    *,
    tenant_id: Any,
    response_date: datetime,
    request_url: str,
    raw_query: dict[str, Any],
) -> Response:
    with get_session() as session:
        earliest = earliest_datestamp(session, tenant_id=tenant_id)
    body = build_identify(
        repository_name=settings.oai_pmh_repository_name,
        base_url=request_url,
        admin_email=settings.oai_pmh_admin_email,
        earliest_datestamp=earliest,
    )
    return xml_response(
        build_envelope(
            response_date=response_date,
            request_url=request_url,
            request_args=make_request_args("Identify", raw_query),
            body=body,
        )
    )


def handle_list_metadata_formats(
    *,
    identifier: str | None,
    response_date: datetime,
    request_url: str,
    raw_query: dict[str, Any],
) -> Response:
    body = build_list_metadata_formats(identifier=identifier)
    return xml_response(
        build_envelope(
            response_date=response_date,
            request_url=request_url,
            request_args=make_request_args("ListMetadataFormats", raw_query),
            body=body,
        )
    )


def handle_list_sets(
    *,
    response_date: datetime,
    request_url: str,
    raw_query: dict[str, Any],
) -> Response:
    return xml_response(
        build_envelope(
            response_date=response_date,
            request_url=request_url,
            request_args=make_request_args("ListSets", raw_query),
            body=build_list_sets(),
        )
    )


def handle_get_record(
    *,
    identifier: str | None,
    metadata_prefix: str | None,
    tenant_id: Any,
    repo_id: str,
    response_date: datetime,
    request_url: str,
    raw_query: dict[str, Any],
) -> Response:
    verb = "GetRecord"
    if not identifier or not metadata_prefix:
        return _error_response(
            verb=verb,
            error=OaiError(
                ERROR_BAD_ARGUMENT,
                "GetRecord requires identifier and metadataPrefix",
            ),
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )
    if metadata_prefix != DC_METADATA_PREFIX:
        return _error_response(
            verb=verb,
            error=OaiError(
                ERROR_CANNOT_DISSEMINATE_FORMAT,
                f"only {DC_METADATA_PREFIX} is supported",
            ),
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )
    pub_id = parse_identifier(identifier)
    if pub_id is None:
        return _error_response(
            verb=verb,
            error=OaiError(ERROR_ID_DOES_NOT_EXIST, "identifier not recognized"),
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )
    with get_session() as session:
        row = session.get(PublishedDataset, pub_id)
        if (
            row is None
            or row.visibility != "org"
            or row.archived_at is not None
            or row.tenant_id != tenant_id
        ):
            return _error_response(
                verb=verb,
                error=OaiError(ERROR_ID_DOES_NOT_EXIST, "identifier not recognized"),
                response_date=response_date,
                request_url=request_url,
                raw_query=raw_query,
            )
        body = "<GetRecord>" + build_record(publication=row, repo_id=repo_id) + "</GetRecord>"
        return xml_response(
            build_envelope(
                response_date=response_date,
                request_url=request_url,
                request_args=make_request_args(verb, raw_query),
                body=body,
            )
        )


def handle_list_records_or_identifiers(
    *,
    verb: str,
    metadata_prefix_arg: str | None,
    from_arg: str | None,
    until_arg: str | None,
    resumption_token: str | None,
    tenant_id: Any,
    repo_id: str,
    response_date: datetime,
    request_url: str,
    raw_query: dict[str, Any],
) -> Response:
    if resumption_token is not None:
        decoded = decode_resumption_token(resumption_token)
        if decoded is None:
            return _error_response(
                verb=verb,
                error=OaiError(
                    ERROR_BAD_RESUMPTION_TOKEN,
                    "token is malformed or expired",
                ),
                response_date=response_date,
                request_url=request_url,
                raw_query=raw_query,
            )
        offset, from_str, until_str = decoded
        effective_from, effective_until = from_str, until_str
        metadata_prefix = DC_METADATA_PREFIX
    else:
        offset = 0
        effective_from, effective_until = from_arg, until_arg
        metadata_prefix = metadata_prefix_arg or DC_METADATA_PREFIX

    if metadata_prefix != DC_METADATA_PREFIX:
        return _error_response(
            verb=verb,
            error=OaiError(
                ERROR_CANNOT_DISSEMINATE_FORMAT,
                f"only {DC_METADATA_PREFIX} is supported",
            ),
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )

    from_dt = parse_oai_datetime(effective_from) if effective_from else None
    if effective_from and from_dt is None:
        return _error_response(
            verb=verb,
            error=OaiError(
                ERROR_BAD_ARGUMENT,
                f"malformed from datestamp: {effective_from[:64]!r}",
            ),
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )
    until_dt = parse_oai_datetime(effective_until) if effective_until else None
    if effective_until and until_dt is None:
        return _error_response(
            verb=verb,
            error=OaiError(
                ERROR_BAD_ARGUMENT,
                f"malformed until datestamp: {effective_until[:64]!r}",
            ),
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )

    with get_session() as session:
        import backend.api.oai_pmh as endpoint_mod

        paged = fetch_publications(
            session,
            tenant_id=tenant_id,
            from_dt=from_dt,
            until_dt=until_dt,
            offset=offset,
            limit=endpoint_mod.PAGE_SIZE,
        )
    if paged.total == 0:
        return _error_response(
            verb=verb,
            error=OaiError(
                ERROR_NO_RECORDS_MATCH,
                "no records match the supplied criteria",
            ),
            response_date=response_date,
            request_url=request_url,
            raw_query=raw_query,
        )

    wrapper = "ListRecords" if verb == "ListRecords" else "ListIdentifiers"
    items: list[str] = []
    for pub in paged.rows:
        if verb == "ListRecords":
            items.append(build_record(publication=pub, repo_id=repo_id))
        else:
            items.append(
                build_record_header(
                    identifier=make_identifier(repo_id, pub.id),
                    datestamp=pub.created_at,
                )
            )

    next_offset = offset + len(paged.rows)
    if next_offset >= paged.total:
        if offset > 0:
            items.append(
                build_resumption_token_element(
                    token=None,
                    cursor=offset,
                    complete_list_size=paged.total,
                )
            )
    else:
        next_token = encode_resumption_token(
            offset=next_offset,
            from_=effective_from,
            until=effective_until,
        )
        items.append(
            build_resumption_token_element(
                token=next_token,
                cursor=offset,
                complete_list_size=paged.total,
            )
        )

    body = f"<{wrapper}>" + "".join(items) + f"</{wrapper}>"
    return xml_response(
        build_envelope(
            response_date=response_date,
            request_url=request_url,
            request_args=make_request_args(verb, raw_query),
            body=body,
        )
    )


def _error_response(
    *,
    verb: str,
    error: OaiError,
    response_date: datetime,
    request_url: str,
    raw_query: dict[str, Any],
) -> Response:
    return xml_response(
        build_envelope(
            response_date=response_date,
            request_url=request_url,
            request_args=make_request_args(verb, raw_query),
            body=build_error(error),
        )
    )


__all__ = [
    "handle_get_record",
    "handle_identify",
    "handle_list_metadata_formats",
    "handle_list_records_or_identifiers",
    "handle_list_sets",
]
