"""Native managed-identity authentication configuration for model serving."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.modules.modeling.azure_container_apps import AzureContainerAppsConfig


def build_container_app_auth(config: AzureContainerAppsConfig) -> dict[str, Any]:
    return {
        "properties": {
            "platform": {"enabled": True},
            "globalValidation": {
                "unauthenticatedClientAction": "Return401",
                "excludedPaths": ["/health"],
            },
            "httpSettings": {"requireHttps": True},
            "identityProviders": {
                "azureActiveDirectory": {
                    "enabled": True,
                    "registration": {
                        "clientId": config.auth_client_id,
                        "openIdIssuer": (
                            f"https://login.microsoftonline.com/{config.auth_tenant_id}/v2.0"
                        ),
                    },
                    "validation": {
                        "allowedAudiences": [config.auth_audience],
                        "defaultAuthorizationPolicy": {
                            "allowedPrincipals": {
                                "identities": list(config.auth_allowed_principal_ids)
                            }
                        },
                    },
                }
            },
        }
    }


def auth_footprint(payload: dict) -> dict:
    """Normalize only the native token policy; no secrets enter a publication."""
    properties = payload["properties"]
    validation = properties["globalValidation"]
    providers = properties["identityProviders"]
    aad = providers["azureActiveDirectory"]
    registration = aad["registration"]
    token = aad["validation"]
    policy = token["defaultAuthorizationPolicy"]
    principals = policy["allowedPrincipals"]
    if (
        properties["platform"]["enabled"] is not True
        or validation["unauthenticatedClientAction"] != "Return401"
        or validation.get("excludedPaths") != ["/health"]
        or properties["httpSettings"]["requireHttps"] is not True
        or aad["enabled"] is not True
        or any(
            name != "azureActiveDirectory" and row.get("enabled") for name, row in providers.items()
        )
        or policy.get("allowedApplications")
        or principals.get("groups")
        or token.get("jwtClaimChecks")
    ):
        raise ValueError("Native managed-identity authentication is required")

    def values(value):
        if (
            not isinstance(value, list)
            or not value
            or any(not isinstance(item, str) or not item for item in value)
            or len(set(value)) != len(value)
        ):
            raise ValueError("Complete native token policy lists are required")
        return sorted(value)

    return {
        "client_id": registration["clientId"].lower(),
        "issuer": registration["openIdIssuer"].rstrip("/"),
        "audiences": values(token["allowedAudiences"]),
        "identities": [value.lower() for value in values(principals["identities"])],
    }
