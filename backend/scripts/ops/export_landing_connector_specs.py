"""Export the connector registry facts the public integration pages quote.

``landing/data/connector-specs.json`` is what lodgelabs.ai/integrations/ says
about how each connector signs in, the guided setup steps shown beside its
connection form, and what it can write back. Every value comes from the
registered ``Source.spec()`` and the writer registry, so a page cannot claim a
sign-in method, a step, or a write the product does not have.
``backend/tests/unit/pipelines/test_landing_connector_specs.py`` fails when the
committed file drifts from the registry.

Usage, from the repository root::

    LODGE_SECRET_KEY=<any strong value> PYTHONPATH=. \
        python backend/scripts/ops/export_landing_connector_specs.py
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.core.connectors.security.grants import supported_actions
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.writers import WriteRecordType, write_record_types

OUTPUT = Path(__file__).resolve().parents[3] / "landing" / "data" / "connector-specs.json"


def _credential_fields(spec: ConfigSpec) -> list[dict[str, Any]]:
    """The labels of the secret fields a person fills in, never their values."""
    properties = spec.credentials_schema.get("properties") or {}
    required = set(spec.credentials_schema.get("required") or [])
    return [
        {
            "title": str(field.get("title") or key.replace("_", " ").capitalize()),
            "required": key in required,
        }
        for key, field in properties.items()
    ]


def _sign_in(spec: ConfigSpec) -> str:
    if spec.supports_oauth:
        return "provider"
    if spec.credentials_schema.get("properties"):
        return "credentials"
    return "none"


def _writes(kinds: tuple[WriteRecordType, ...]) -> list[dict[str, Any]]:
    """Each writable record type as /api/connectors/types serves it, with operation labels."""
    written = []
    for kind in sorted(kinds, key=lambda item: item.name):
        served = kind.as_dict()
        written.append(
            {
                "record_type": served["label"],
                "operations": [
                    served["action_labels"].get(operation, operation.capitalize())
                    for operation in served["operations"]
                ],
            }
        )
    return written


def connector_specs() -> dict[str, Any]:
    connectors = []
    for connector_type in SourceRegistry.list_types():
        source_cls = SourceRegistry.get(connector_type)
        spec = source_cls.spec()
        guide = spec.setup_guide
        writes = _writes(write_record_types(connector_type))
        if "gmail.send" in supported_actions(connector_type):
            writes.append({"record_type": "Email message", "operations": ["Send"]})
        connectors.append(
            {
                "connector_type": connector_type,
                "display_name": spec.display_name,
                "sign_in": _sign_in(spec),
                "api_key_alternative": spec.api_key_alternative,
                "sign_in_schemes": (
                    [scheme.title for scheme in spec.auth.schemes.values()] if spec.auth else []
                ),
                "credentials": _credential_fields(spec),
                # The spec field is filled at the API layer; the class method is the source.
                "needs_enablement": source_cls.has_eligibility_check(),
                "setup_guide": (
                    {
                        "console_label": guide.console_label,
                        "console_url": guide.console_url,
                        "steps": list(guide.steps),
                    }
                    if guide
                    else None
                ),
                "writes": writes,
            }
        )
    return {
        "generated_by": "backend/scripts/ops/export_landing_connector_specs.py",
        "connectors": connectors,
    }


def render() -> str:
    return json.dumps(connector_specs(), indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    OUTPUT.write_text(render(), encoding="utf-8")
    print(f"Wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
