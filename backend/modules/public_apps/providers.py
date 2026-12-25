"""Identity-provider presets: from the one value an owner knows to verification settings.

An owner picks their provider and gives the value they already have (a project
URL, a domain, a project id, ...). The preset derives the issuer, where the
signing keys are published, the default audience and algorithms, and the
claims worth exposing. Derived values are suggestions: the owner sees every one
of them and may edit any before saving.

Generic OpenID Connect providers derive nothing locally: their issuer's
discovery document names the key set, and is fetched through the egress guard
(``signing_keys.discover_openid_configuration``).

The provider facts below follow each provider's documentation:

* Supabase: issuer ``<project URL>/auth/v1``, keys at
  ``<project URL>/auth/v1/.well-known/jwks.json``, ``aud`` ``authenticated``,
  ``sub`` the user id; asymmetric keys are ES256 or RS256, legacy projects sign
  with an HS256 shared secret.
* Auth0: issuer ``https://<domain>/`` (with the trailing slash), keys at
  ``https://<domain>/.well-known/jwks.json``, ``aud`` the API identifier.
* Clerk: issuer is the Frontend API URL, keys at
  ``<Frontend API URL>/.well-known/jwks.json``; session tokens carry no ``aud``,
  so the owner adds one in a JWT template.
* Firebase Auth: issuer ``https://securetoken.google.com/<project id>``,
  ``aud`` the project id, RS256 keys published by Google for
  ``securetoken@system.gserviceaccount.com``.
* Amazon Cognito: issuer ``https://cognito-idp.<region>.amazonaws.com/<pool id>``,
  keys at ``<issuer>/.well-known/jwks.json``; ID tokens carry the app client id
  as ``aud``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from backend.modules.public_apps.access_values import (
    HOST,
    InvalidPublicAppAccess,
    https_origin,
    https_url,
    text_value,
)

PROVIDER_SUPABASE = "supabase"
PROVIDER_AUTH0 = "auth0"
PROVIDER_CLERK = "clerk"
PROVIDER_FIREBASE = "firebase"
PROVIDER_COGNITO = "cognito"
PROVIDER_OIDC = "oidc"
PROVIDER_CUSTOM = "custom"
PROVIDERS = (
    PROVIDER_SUPABASE,
    PROVIDER_AUTH0,
    PROVIDER_CLERK,
    PROVIDER_FIREBASE,
    PROVIDER_COGNITO,
    PROVIDER_OIDC,
    PROVIDER_CUSTOM,
)

#: The inputs each preset takes, by name.
PROVIDER_INPUTS: dict[str, tuple[str, ...]] = {
    PROVIDER_SUPABASE: ("project_url",),
    PROVIDER_AUTH0: ("domain",),
    PROVIDER_CLERK: ("frontend_api_url",),
    PROVIDER_FIREBASE: ("project_id",),
    PROVIDER_COGNITO: ("region", "user_pool_id"),
    PROVIDER_OIDC: ("issuer",),
    PROVIDER_CUSTOM: (),
}

FIREBASE_JWKS_URL = (
    "https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com"
)
_FIREBASE_PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{3,61}[a-z0-9]$")
_COGNITO_REGION = re.compile(r"^[a-z]{2}(?:-gov)?-[a-z]+-[0-9]$")
_COGNITO_POOL_ID = re.compile(r"^([a-z]{2}(?:-gov)?-[a-z]+-[0-9])_[0-9A-Za-z]{1,55}$")
OIDC_DISCOVERY_PATH = "/.well-known/openid-configuration"


@dataclass(frozen=True)
class DerivedSettings:
    """What a preset fills in. ``None`` or empty means the owner must supply it."""

    issuer: str | None = None
    jwks_url: str | None = None
    audiences: tuple[str, ...] = ()
    algorithms: tuple[str, ...] = ("RS256",)
    claims: tuple[str, ...] = ("sub", "email", "name")
    #: Set for generic OpenID Connect: where the key set is discovered.
    discovery_url: str | None = None


def validate_provider_input(provider: Any, raw: Any) -> dict[str, str]:
    """The preset's inputs, each checked; nothing else is kept."""

    if provider not in PROVIDERS:
        raise InvalidPublicAppAccess(f"Unknown identity provider {provider!r}.")
    if not isinstance(raw, dict):
        raise InvalidPublicAppAccess("Provider details must be an object.")
    names = PROVIDER_INPUTS[provider]
    unknown = sorted(set(raw) - set(names))
    if unknown:
        raise InvalidPublicAppAccess(f"Unknown provider details: {', '.join(unknown)}.")
    values = {name: raw[name] for name in names if raw.get(name) not in (None, "")}
    if not values:
        return {}
    missing = [name for name in names if name not in values]
    if missing:
        raise InvalidPublicAppAccess(f"Enter the {missing[0].replace('_', ' ')}.")
    return _checked_inputs(provider, values)


def _domain(value: Any) -> str:
    domain = text_value(value, field="Domain", max_chars=253).lower()
    domain = domain.removeprefix("https://").rstrip("/")
    if not HOST.fullmatch(domain):
        raise InvalidPublicAppAccess("Enter the domain as host name only, like tenant.auth0.com.")
    return domain


def _checked_inputs(provider: str, values: dict[str, Any]) -> dict[str, str]:
    if provider == PROVIDER_SUPABASE:
        return {"project_url": https_origin(values["project_url"], field="Project URL")}
    if provider == PROVIDER_AUTH0:
        return {"domain": _domain(values["domain"])}
    if provider == PROVIDER_CLERK:
        return {
            "frontend_api_url": https_origin(values["frontend_api_url"], field="Frontend API URL")
        }
    if provider == PROVIDER_FIREBASE:
        project_id = text_value(values["project_id"], field="Project id", max_chars=63)
        if not _FIREBASE_PROJECT_ID.fullmatch(project_id):
            raise InvalidPublicAppAccess(
                "A Firebase project id is lowercase letters, digits and dashes."
            )
        return {"project_id": project_id}
    if provider == PROVIDER_COGNITO:
        region = text_value(values["region"], field="Region", max_chars=32)
        pool = text_value(values["user_pool_id"], field="User pool id", max_chars=64)
        pool_match = _COGNITO_POOL_ID.fullmatch(pool)
        if not _COGNITO_REGION.fullmatch(region):
            raise InvalidPublicAppAccess("Enter the AWS region, like us-east-1.")
        if pool_match is None or pool_match.group(1) != region:
            raise InvalidPublicAppAccess(
                "Enter the user pool id of that region, like us-east-1_AbC123dEf."
            )
        return {"region": region, "user_pool_id": pool}
    if provider == PROVIDER_OIDC:
        return {"issuer": https_url(values["issuer"], field="Issuer")}
    raise InvalidPublicAppAccess("The custom provider takes no details.")


def _keys_at(issuer: str) -> str:
    return issuer.rstrip("/") + "/.well-known/jwks.json"


def derive_settings(provider: str, provider_input: dict[str, str]) -> DerivedSettings:
    """What the preset fills in from its (validated) inputs."""

    if not provider_input:
        return DerivedSettings()
    if provider == PROVIDER_SUPABASE:
        issuer = provider_input["project_url"] + "/auth/v1"
        return DerivedSettings(
            issuer=issuer,
            jwks_url=_keys_at(issuer),
            audiences=("authenticated",),
            algorithms=("ES256", "RS256"),
            claims=("sub", "email", "user_metadata", "app_metadata"),
        )
    if provider == PROVIDER_AUTH0:
        issuer = f"https://{provider_input['domain']}/"
        return DerivedSettings(issuer=issuer, jwks_url=_keys_at(issuer))
    if provider == PROVIDER_CLERK:
        issuer = provider_input["frontend_api_url"]
        return DerivedSettings(issuer=issuer, jwks_url=_keys_at(issuer))
    if provider == PROVIDER_FIREBASE:
        project_id = provider_input["project_id"]
        return DerivedSettings(
            issuer=f"https://securetoken.google.com/{project_id}",
            jwks_url=FIREBASE_JWKS_URL,
            audiences=(project_id,),
        )
    if provider == PROVIDER_COGNITO:
        issuer = (
            f"https://cognito-idp.{provider_input['region']}.amazonaws.com/"
            f"{provider_input['user_pool_id']}"
        )
        return DerivedSettings(issuer=issuer, jwks_url=_keys_at(issuer))
    if provider == PROVIDER_OIDC:
        issuer = provider_input["issuer"]
        return DerivedSettings(
            issuer=issuer, discovery_url=issuer.rstrip("/") + OIDC_DISCOVERY_PATH
        )
    return DerivedSettings()


__all__ = [
    "FIREBASE_JWKS_URL",
    "OIDC_DISCOVERY_PATH",
    "PROVIDERS",
    "PROVIDER_AUTH0",
    "PROVIDER_CLERK",
    "PROVIDER_COGNITO",
    "PROVIDER_CUSTOM",
    "PROVIDER_FIREBASE",
    "PROVIDER_INPUTS",
    "PROVIDER_OIDC",
    "PROVIDER_SUPABASE",
    "DerivedSettings",
    "derive_settings",
    "validate_provider_input",
]
