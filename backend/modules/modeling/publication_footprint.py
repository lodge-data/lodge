"""Normalize the native ACA resource contract without copying credentials or signed URLs."""

import re
from decimal import Decimal, InvalidOperation


def _memory_mib(value):
    if not isinstance(value, str):
        raise ValueError("A native memory quantity is required")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(Mi|Gi)", value)
    if match is None:
        raise ValueError("Unsupported native memory quantity")
    result = Decimal(match[1]) * (1024 if match[2] == "Gi" else 1)
    if result <= 0 or result != int(result):
        raise ValueError("Memory must use complete positive MiB")
    return int(result)


def provider_footprint(payload: dict) -> dict:
    properties = payload["properties"]
    template = properties["template"]
    containers = template["containers"]
    if len(containers) != 1 or containers[0]["name"] != "model":
        raise ValueError("Exactly the native model container is required")
    container = containers[0]
    for owner, name in (
        (container, "command"),
        (container, "args"),
        (container, "volumeMounts"),
        (template, "initContainers"),
        (template, "volumes"),
    ):
        if owner.get(name) not in (None, []):
            raise ValueError("Native execution must not override its image or mount extra code")
    names = {
        "AZURE_CLIENT_ID",
        "LODGE_MODEL_DEPLOYMENT_ID",
        "LODGE_MODEL_MANIFEST_URL",
        "LODGE_MODEL_MANIFEST_SHA256",
        "LODGE_MODEL_MAX_ROWS",
        "LODGE_MODEL_MAX_REQUEST_BYTES",
    }
    if any(
        set(entry) - {"name", "value", "secretRef"}
        or entry.get("secretRef") not in (None, "")
        or not isinstance(entry.get("value"), str)
        for entry in container["env"]
    ):
        raise ValueError("Native environment requires literal declared values")
    env = {entry["name"]: entry.get("value") for entry in container["env"]}
    if len(env) != len(container["env"]) or set(env) != names:
        raise ValueError("Exactly the native runtime environment names are required")
    ingress = properties["configuration"]["ingress"]
    resources = container["resources"]
    try:
        cpu = Decimal(str(resources["cpu"])) * 1000
    except InvalidOperation:
        raise ValueError("A native CPU quantity is required") from None
    if not cpu.is_finite() or cpu <= 0 or cpu != int(cpu):
        raise ValueError("CPU must use complete positive millicores")
    scale = template["scale"]
    # ARM materializes these documented defaults when reading a native payload.
    # https://learn.microsoft.com/javascript/api/@azure/arm-appcontainers/scale
    scale = {
        **scale,
        "cooldownPeriod": scale.get("cooldownPeriod", 300),
        "pollingInterval": scale.get("pollingInterval", 30),
    }
    from backend.modules.modeling.azure_container_apps_auth import auth_footprint

    return {
        "location": "".join(payload["location"].lower().split()),
        "identity": next(iter(payload["identity"]["userAssignedIdentities"])).lower()
        if len(payload["identity"]["userAssignedIdentities"]) == 1
        else None,
        "environment_id": properties["environmentId"].lower(),
        "workload_profile": properties["workloadProfileName"],
        "revision_mode": properties["configuration"]["activeRevisionsMode"],
        "ingress": {
            **{key: ingress[key] for key in ("external", "allowInsecure", "targetPort")},
            "transport": ingress["transport"].lower(),
        },
        "image": container["image"],
        "resources": {"cpu_millicores": int(cpu), "memory_mib": _memory_mib(resources["memory"])},
        "ephemeral_storage_mib": _memory_mib(resources["ephemeralStorage"])
        if resources.get("ephemeralStorage") not in (None, "")
        else None,
        "scale": scale,
        "environment": env,
        "authentication": auth_footprint(payload["auth_config"]),
    }


def require_execution_provider(payload: dict, identity: dict) -> None:
    from backend.modules.modeling.managed_specs import canonical_hash

    properties = payload["properties"]
    if (
        payload["id"].lower() != identity["resource_id"].lower()
        or payload["auth_config"]["id"].lower()
        != (identity["resource_id"] + "/authConfigs/current").lower()
        or properties["provisioningState"] != "Succeeded"
        or properties["latestReadyRevisionName"] != identity["provider_revision"]
        or properties["latestRevisionName"] != identity["provider_revision"]
        or canonical_hash(provider_footprint(payload)) != identity["provider_footprint_sha256"]
    ):
        raise ValueError("Execution was not captured on the exact certified provider revision")
    traffic = properties["configuration"]["ingress"]["traffic"]
    if (
        len(traffic) != 1
        or traffic[0]["weight"] != 100
        or not (
            traffic[0].get("latestRevision") is True
            or traffic[0].get("revisionName") == identity["provider_revision"]
        )
    ):
        raise ValueError("Execution provider traffic was not pinned to one certified revision")
