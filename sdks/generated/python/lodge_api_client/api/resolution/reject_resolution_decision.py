from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.committed_resolution_review import CommittedResolutionReview
from ...models.decision_reject_body import DecisionRejectBody
from ...models.http_validation_error import HTTPValidationError
from ...models.rejected_resolution_review import RejectedResolutionReview
from ...types import Response


def _get_kwargs(
    decision_id: UUID,
    *,
    body: DecisionRejectBody,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/entity-resolution-decisions/{decision_id}/reject".format(
            decision_id=quote(str(decision_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> CommittedResolutionReview | RejectedResolutionReview | HTTPValidationError | None:
    if response.status_code == 200:

        def _parse_response_200(data: object) -> CommittedResolutionReview | RejectedResolutionReview:
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "action",
                    "candidate_entity_id",
                    "candidate_entity_snapshot",
                    "candidate_id",
                    "candidate_source_kind",
                    "contract_id",
                    "contract_version",
                    "created_at",
                    "decided_at",
                    "decided_by",
                    "decided_via",
                    "decision_note",
                    "entity_type_name",
                    "evidence",
                    "evidence_label",
                    "evidence_value",
                    "explanation",
                    "id",
                    "pair_key",
                    "predicted_confidence",
                    "predicted_outcome",
                    "prediction_metadata",
                    "project_id",
                    "proposed_by_run_id",
                    "proposed_by_run_node_id",
                    "protected",
                    "resolution_disposition",
                    "resolved_outcome",
                    "retired_entity_id",
                    "reversible",
                    "score",
                    "source_entity_id",
                    "source_entity_snapshot",
                    "source_kind",
                    "status",
                    "tenant_id",
                    "type",
                    "updated_at",
                    "winner_entity_id",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "action" in data:
                    field_value = data["action"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "candidate_entity_id" not in data:
                    raise TypeError("Missing required response field")
                if "candidate_entity_id" in data:
                    field_value = data["candidate_entity_id"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "candidate_entity_snapshot" not in data:
                    raise TypeError("Missing required response field")
                if "candidate_entity_snapshot" in data:
                    field_value = data["candidate_entity_snapshot"]
                    if type(field_value) not in [dict]:
                        raise TypeError("Invalid response field type")
                if "candidate_id" in data:
                    field_value = data["candidate_id"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "candidate_source_kind" in data:
                    field_value = data["candidate_source_kind"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "contract_id" in data:
                    field_value = data["contract_id"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "contract_version" in data:
                    field_value = data["contract_version"]
                    if type(field_value) not in [int, type(None)]:
                        raise TypeError("Invalid response field type")
                if "created_at" not in data:
                    raise TypeError("Missing required response field")
                if "created_at" in data:
                    field_value = data["created_at"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "decided_at" not in data:
                    raise TypeError("Missing required response field")
                if "decided_at" in data:
                    field_value = data["decided_at"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "decided_by" not in data:
                    raise TypeError("Missing required response field")
                if "decided_by" in data:
                    field_value = data["decided_by"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "decided_via" in data:
                    field_value = data["decided_via"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "decision_note" not in data:
                    raise TypeError("Missing required response field")
                if "decision_note" in data:
                    field_value = data["decision_note"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "entity_type_name" not in data:
                    raise TypeError("Missing required response field")
                if "entity_type_name" in data:
                    field_value = data["entity_type_name"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "evidence" in data:
                    field_value = data["evidence"]
                    if type(field_value) not in [dict, type(None)]:
                        raise TypeError("Invalid response field type")
                if "evidence_label" not in data:
                    raise TypeError("Missing required response field")
                if "evidence_label" in data:
                    field_value = data["evidence_label"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "evidence_value" not in data:
                    raise TypeError("Missing required response field")
                if "evidence_value" in data:
                    field_value = data["evidence_value"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "explanation" in data:
                    field_value = data["explanation"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "id" not in data:
                    raise TypeError("Missing required response field")
                if "id" in data:
                    field_value = data["id"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "pair_key" not in data:
                    raise TypeError("Missing required response field")
                if "pair_key" in data:
                    field_value = data["pair_key"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "predicted_confidence" not in data:
                    raise TypeError("Missing required response field")
                if "predicted_confidence" in data:
                    field_value = data["predicted_confidence"]
                    if type(field_value) not in [int, float, type(None)]:
                        raise TypeError("Invalid response field type")
                if "predicted_outcome" not in data:
                    raise TypeError("Missing required response field")
                if "predicted_outcome" in data:
                    field_value = data["predicted_outcome"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "prediction_metadata" not in data:
                    raise TypeError("Missing required response field")
                if "prediction_metadata" in data:
                    field_value = data["prediction_metadata"]
                    if type(field_value) not in [dict]:
                        raise TypeError("Invalid response field type")
                if "project_id" not in data:
                    raise TypeError("Missing required response field")
                if "project_id" in data:
                    field_value = data["project_id"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "proposed_by_run_id" not in data:
                    raise TypeError("Missing required response field")
                if "proposed_by_run_id" in data:
                    field_value = data["proposed_by_run_id"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "proposed_by_run_node_id" not in data:
                    raise TypeError("Missing required response field")
                if "proposed_by_run_node_id" in data:
                    field_value = data["proposed_by_run_node_id"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "protected" not in data:
                    raise TypeError("Missing required response field")
                if "protected" in data:
                    field_value = data["protected"]
                    if type(field_value) not in [bool]:
                        raise TypeError("Invalid response field type")
                if "resolution_disposition" not in data:
                    raise TypeError("Missing required response field")
                if "resolution_disposition" in data:
                    field_value = data["resolution_disposition"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "resolved_outcome" not in data:
                    raise TypeError("Missing required response field")
                if "resolved_outcome" in data:
                    field_value = data["resolved_outcome"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "retired_entity_id" not in data:
                    raise TypeError("Missing required response field")
                if "retired_entity_id" in data:
                    field_value = data["retired_entity_id"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "reversible" in data:
                    field_value = data["reversible"]
                    if type(field_value) not in [bool]:
                        raise TypeError("Invalid response field type")
                if "score" in data:
                    field_value = data["score"]
                    if type(field_value) not in [int, float, type(None)]:
                        raise TypeError("Invalid response field type")
                if "source_entity_id" not in data:
                    raise TypeError("Missing required response field")
                if "source_entity_id" in data:
                    field_value = data["source_entity_id"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "source_entity_snapshot" not in data:
                    raise TypeError("Missing required response field")
                if "source_entity_snapshot" in data:
                    field_value = data["source_entity_snapshot"]
                    if type(field_value) not in [dict]:
                        raise TypeError("Invalid response field type")
                if "source_kind" not in data:
                    raise TypeError("Missing required response field")
                if "source_kind" in data:
                    field_value = data["source_kind"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "status" not in data:
                    raise TypeError("Missing required response field")
                if "status" in data:
                    field_value = data["status"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "tenant_id" not in data:
                    raise TypeError("Missing required response field")
                if "tenant_id" in data:
                    field_value = data["tenant_id"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "type" not in data:
                    raise TypeError("Missing required response field")
                if "type" in data:
                    field_value = data["type"]
                    if type(field_value) is not str or field_value != "review_result":
                        raise ValueError("Response field does not match its literal")
                if "updated_at" not in data:
                    raise TypeError("Missing required response field")
                if "updated_at" in data:
                    field_value = data["updated_at"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "winner_entity_id" not in data:
                    raise TypeError("Missing required response field")
                if "winner_entity_id" in data:
                    field_value = data["winner_entity_id"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")

                response_200_type_0 = RejectedResolutionReview.from_dict(data)

                return response_200_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            if not isinstance(data, dict):
                raise TypeError()
            if not isinstance(data, dict) or set(data) - {
                "action",
                "decision_id",
                "results_withheld",
                "type",
            }:
                raise TypeError("Unexpected fields in closed response")
            if "action" not in data:
                raise TypeError("Missing required response field")
            if "action" in data:
                field_value = data["action"]
                if type(field_value) not in [str]:
                    raise TypeError("Invalid response field type")
            if "decision_id" not in data:
                raise TypeError("Missing required response field")
            if "decision_id" in data:
                field_value = data["decision_id"]
                if type(field_value) not in [str]:
                    raise TypeError("Invalid response field type")
            if "results_withheld" not in data:
                raise TypeError("Missing required response field")
            if "results_withheld" in data:
                field_value = data["results_withheld"]
                if type(field_value) is not bool or field_value != True:
                    raise ValueError("Response field does not match its literal")
            if "type" not in data:
                raise TypeError("Missing required response field")
            if "type" in data:
                field_value = data["type"]
                if type(field_value) is not str or field_value != "committed_action":
                    raise ValueError("Response field does not match its literal")

            response_200_type_1 = CommittedResolutionReview.from_dict(data)

            return response_200_type_1

        response_200 = _parse_response_200(response.json())

        return response_200

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[CommittedResolutionReview | RejectedResolutionReview | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    decision_id: UUID,
    *,
    client: AuthenticatedClient,
    body: DecisionRejectBody,
) -> Response[CommittedResolutionReview | RejectedResolutionReview | HTTPValidationError]:
    """Reject Resolution Decision

    Args:
        decision_id (UUID):
        body (DecisionRejectBody): A person's cannot-link. Always protected: only another person's
            explicit
            decision changes it.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[CommittedResolutionReview | RejectedResolutionReview | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        decision_id=decision_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    decision_id: UUID,
    *,
    client: AuthenticatedClient,
    body: DecisionRejectBody,
) -> CommittedResolutionReview | RejectedResolutionReview | HTTPValidationError | None:
    """Reject Resolution Decision

    Args:
        decision_id (UUID):
        body (DecisionRejectBody): A person's cannot-link. Always protected: only another person's
            explicit
            decision changes it.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        CommittedResolutionReview | RejectedResolutionReview | HTTPValidationError
    """

    return sync_detailed(
        decision_id=decision_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    decision_id: UUID,
    *,
    client: AuthenticatedClient,
    body: DecisionRejectBody,
) -> Response[CommittedResolutionReview | RejectedResolutionReview | HTTPValidationError]:
    """Reject Resolution Decision

    Args:
        decision_id (UUID):
        body (DecisionRejectBody): A person's cannot-link. Always protected: only another person's
            explicit
            decision changes it.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[CommittedResolutionReview | RejectedResolutionReview | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        decision_id=decision_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    decision_id: UUID,
    *,
    client: AuthenticatedClient,
    body: DecisionRejectBody,
) -> CommittedResolutionReview | RejectedResolutionReview | HTTPValidationError | None:
    """Reject Resolution Decision

    Args:
        decision_id (UUID):
        body (DecisionRejectBody): A person's cannot-link. Always protected: only another person's
            explicit
            decision changes it.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        CommittedResolutionReview | RejectedResolutionReview | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            decision_id=decision_id,
            client=client,
            body=body,
        )
    ).parsed
