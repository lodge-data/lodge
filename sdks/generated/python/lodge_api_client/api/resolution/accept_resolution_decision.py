from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.accepted_resolution_review import AcceptedResolutionReview
from ...models.committed_resolution_review import CommittedResolutionReview
from ...models.decision_accept_body import DecisionAcceptBody
from ...models.http_validation_error import HTTPValidationError
from ...models.linked_resolution_review import LinkedResolutionReview
from ...types import Response


def _get_kwargs(
    decision_id: UUID,
    *,
    body: DecisionAcceptBody,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/entity-resolution-decisions/{decision_id}/accept".format(
            decision_id=quote(str(decision_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview | HTTPValidationError | None:
    if response.status_code == 200:

        def _parse_response_200(
            data: object,
        ) -> AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview:
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "decision",
                    "keeper_entity_id",
                    "merge_history",
                    "retired_entity_id",
                    "type",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "decision" not in data:
                    raise TypeError("Missing required response field")
                if "decision" in data:
                    field_value = data["decision"]
                    pass
                if "keeper_entity_id" not in data:
                    raise TypeError("Missing required response field")
                if "keeper_entity_id" in data:
                    field_value = data["keeper_entity_id"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "merge_history" not in data:
                    raise TypeError("Missing required response field")
                if "merge_history" in data:
                    field_value = data["merge_history"]
                    pass
                if "retired_entity_id" not in data:
                    raise TypeError("Missing required response field")
                if "retired_entity_id" in data:
                    field_value = data["retired_entity_id"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "type" not in data:
                    raise TypeError("Missing required response field")
                if "type" in data:
                    field_value = data["type"]
                    if type(field_value) is not str or field_value != "review_result":
                        raise ValueError("Response field does not match its literal")

                response_200_type_0 = AcceptedResolutionReview.from_dict(data)

                return response_200_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            try:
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
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            if not isinstance(data, dict):
                raise TypeError()
            if not isinstance(data, dict) or set(data) - {
                "decision",
                "from_entity_id",
                "relationship_id",
                "relationship_type",
                "to_entity_id",
                "type",
            }:
                raise TypeError("Unexpected fields in closed response")
            if "decision" not in data:
                raise TypeError("Missing required response field")
            if "decision" in data:
                field_value = data["decision"]
                pass
            if "from_entity_id" not in data:
                raise TypeError("Missing required response field")
            if "from_entity_id" in data:
                field_value = data["from_entity_id"]
                if type(field_value) not in [str]:
                    raise TypeError("Invalid response field type")
            if "relationship_id" not in data:
                raise TypeError("Missing required response field")
            if "relationship_id" in data:
                field_value = data["relationship_id"]
                if type(field_value) not in [str]:
                    raise TypeError("Invalid response field type")
            if "relationship_type" not in data:
                raise TypeError("Missing required response field")
            if "relationship_type" in data:
                field_value = data["relationship_type"]
                if type(field_value) not in [str]:
                    raise TypeError("Invalid response field type")
            if "to_entity_id" not in data:
                raise TypeError("Missing required response field")
            if "to_entity_id" in data:
                field_value = data["to_entity_id"]
                if type(field_value) not in [str]:
                    raise TypeError("Invalid response field type")
            if "type" not in data:
                raise TypeError("Missing required response field")
            if "type" in data:
                field_value = data["type"]
                if type(field_value) is not str or field_value != "link_result":
                    raise ValueError("Response field does not match its literal")

            response_200_type_2 = LinkedResolutionReview.from_dict(data)

            return response_200_type_2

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
) -> Response[AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview | HTTPValidationError]:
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
    body: DecisionAcceptBody,
) -> Response[AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview | HTTPValidationError]:
    """Accept Resolution Decision

     Accept a proposed decision: merge the pair, or link it when it spans two projects.

    Args:
        decision_id (UUID):
        body (DecisionAcceptBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview | HTTPValidationError]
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
    body: DecisionAcceptBody,
) -> AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview | HTTPValidationError | None:
    """Accept Resolution Decision

     Accept a proposed decision: merge the pair, or link it when it spans two projects.

    Args:
        decision_id (UUID):
        body (DecisionAcceptBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview | HTTPValidationError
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
    body: DecisionAcceptBody,
) -> Response[AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview | HTTPValidationError]:
    """Accept Resolution Decision

     Accept a proposed decision: merge the pair, or link it when it spans two projects.

    Args:
        decision_id (UUID):
        body (DecisionAcceptBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview | HTTPValidationError]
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
    body: DecisionAcceptBody,
) -> AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview | HTTPValidationError | None:
    """Accept Resolution Decision

     Accept a proposed decision: merge the pair, or link it when it spans two projects.

    Args:
        decision_id (UUID):
        body (DecisionAcceptBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AcceptedResolutionReview | CommittedResolutionReview | LinkedResolutionReview | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            decision_id=decision_id,
            client=client,
            body=body,
        )
    ).parsed
