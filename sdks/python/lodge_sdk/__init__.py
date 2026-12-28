"""Lodge Python SDK.

The client core (:class:`LodgeClient`, :class:`ApiError`) plus the namespace
modules that mirror the TypeScript SDK method for method: ``ontology``,
``operations``, ``assets`` and ``network``. Code written against the App
Workspace module moves here by swapping the import for
``LodgeClient(...).ontology(project_id)`` and its siblings.

Usage::

    from lodge_sdk import ApiError, LodgeClient

    with LodgeClient(
        base_url="https://lodge.acme.example",
        api_key="exk_...",
    ) as client:
        try:
            entities = client.ontology(project_id).list_entities(limit=50)
        except ApiError as exc:
            print(exc.status, exc.body)
            raise
"""

from lodge_sdk.access import Access, AccessRequestError
from lodge_sdk.app_client import LodgeAppClient, TokenProvider
from lodge_sdk.assets import AssetReads, AssetRequestError, sniff_image_content_type
from lodge_sdk.client import BinaryResponse, LodgeClient, LodgeWarning
from lodge_sdk.errors import ApiError
from lodge_sdk.http_resilience import RetryPolicy
from lodge_sdk.network import NetworkReads, NetworkRequestError
from lodge_sdk.ontology import OntologyReads, OntologyRequestError
from lodge_sdk.operations import OperationRequestError, Operations
from lodge_sdk.summary_retry import SummaryRetryPolicy

__all__ = [
    "Access",
    "AccessRequestError",
    "ApiError",
    "AssetReads",
    "AssetRequestError",
    "BinaryResponse",
    "LodgeAppClient",
    "LodgeClient",
    "LodgeWarning",
    "NetworkReads",
    "NetworkRequestError",
    "OntologyReads",
    "OntologyRequestError",
    "OperationRequestError",
    "Operations",
    "RetryPolicy",
    "SummaryRetryPolicy",
    "TokenProvider",
    "sniff_image_content_type",
]
