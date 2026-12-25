from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.operational_rule_read import OperationalRuleRead
from ...models.set_rule_enabled_request import SetRuleEnabledRequest
from ...types import Response


def _get_kwargs(
    rule_id: UUID,
    *,
    body: SetRuleEnabledRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/operational-rules/{rule_id}/enabled".format(
            rule_id=quote(str(rule_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | OperationalRuleRead | None:
    if response.status_code == 200:
        response_200 = OperationalRuleRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | OperationalRuleRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    rule_id: UUID,
    *,
    client: AuthenticatedClient,
    body: SetRuleEnabledRequest,
) -> Response[HTTPValidationError | OperationalRuleRead]:
    """Set Operational Rule Enabled

     Arm or disarm a rule.

    Govern grade, not write: arming one changes what the project does when
    nobody is looking, which is a different kind of decision from editing a
    document.

    Args:
        rule_id (UUID):
        body (SetRuleEnabledRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | OperationalRuleRead]
    """

    kwargs = _get_kwargs(
        rule_id=rule_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    rule_id: UUID,
    *,
    client: AuthenticatedClient,
    body: SetRuleEnabledRequest,
) -> HTTPValidationError | OperationalRuleRead | None:
    """Set Operational Rule Enabled

     Arm or disarm a rule.

    Govern grade, not write: arming one changes what the project does when
    nobody is looking, which is a different kind of decision from editing a
    document.

    Args:
        rule_id (UUID):
        body (SetRuleEnabledRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | OperationalRuleRead
    """

    return sync_detailed(
        rule_id=rule_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    rule_id: UUID,
    *,
    client: AuthenticatedClient,
    body: SetRuleEnabledRequest,
) -> Response[HTTPValidationError | OperationalRuleRead]:
    """Set Operational Rule Enabled

     Arm or disarm a rule.

    Govern grade, not write: arming one changes what the project does when
    nobody is looking, which is a different kind of decision from editing a
    document.

    Args:
        rule_id (UUID):
        body (SetRuleEnabledRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | OperationalRuleRead]
    """

    kwargs = _get_kwargs(
        rule_id=rule_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    rule_id: UUID,
    *,
    client: AuthenticatedClient,
    body: SetRuleEnabledRequest,
) -> HTTPValidationError | OperationalRuleRead | None:
    """Set Operational Rule Enabled

     Arm or disarm a rule.

    Govern grade, not write: arming one changes what the project does when
    nobody is looking, which is a different kind of decision from editing a
    document.

    Args:
        rule_id (UUID):
        body (SetRuleEnabledRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | OperationalRuleRead
    """

    return (
        await asyncio_detailed(
            rule_id=rule_id,
            client=client,
            body=body,
        )
    ).parsed
