"""Cross-stack drift test for connector documentation.

Every backend-registered connector type must have a setup guide under
``docs/connectors/`` and an entry in that directory's connector index.
The docs site publishes a separate allowlist of customer-facing pages.

The connector-type to doc-filename mapping is mostly mechanical
(``connector_type.replace("_", "-")``) but two cases need explicit
aliases: ``postgres_readonly`` is documented at ``postgres.md``
(historical), and connectors that share a setup flow share a guide
(``college-sports-data.md``, ``collaboration.md``, ``manufacturing.md``,
``twilio.md``).

There is intentionally no "known undocumented" allowlist. A connector
without docs is not done.
"""

from __future__ import annotations

from pathlib import Path

import pytest

# Side-effect import: ensures every concrete Source module runs its
# ``@SourceRegistry.register`` decorator before we read the registry.
import backend.core.connectors.sources  # noqa: F401
from backend.core.connectors.sources.registry import SourceRegistry

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
DOCS_CONNECTORS = REPO_ROOT / "docs" / "connectors"
INDEX_PATH = DOCS_CONNECTORS / "README.md"

# When the test runs inside the api container without ``docs/``
# mounted (the prod image doesn't COPY it; the dev compose mounts
# it read-only — see ``docker-compose.dev.yml``), skip rather than
# misreport. Local CI from the host filesystem and GitHub Actions
# both see the full checkout, where this directory exists.
_SKIP_REASON = "docs/connectors/ not visible in this test environment"


# Maps connector_type -> doc filename stem (without ``.md``) for the
# cases where the names don't match 1:1. Add here only when the
# connector is genuinely documented in the aliased file. Don't use
# this to paper over a missing doc.
DOC_ALIASES: dict[str, str] = {
    "postgres_readonly": "postgres",
    "college_football_data": "college-sports-data",
    "college_basketball_data": "college-sports-data",
    "asana": "collaboration",
    "jira": "collaboration",
    "slack": "collaboration",
    "epicor": "manufacturing",
    "erpnext": "manufacturing",
    "lodge_sms": "twilio",
    "paperless_parts": "manufacturing",
}


def _expected_doc_stem(connector_type: str) -> str:
    return DOC_ALIASES.get(connector_type, connector_type.replace("_", "-"))


def _doc_exists(connector_type: str) -> bool:
    return (DOCS_CONNECTORS / f"{_expected_doc_stem(connector_type)}.md").exists()


def _registered_connector_types() -> set[str]:
    return set(SourceRegistry.list_types())


def _require_docs_dir() -> None:
    if not DOCS_CONNECTORS.is_dir():
        pytest.skip(_SKIP_REASON)


def test_every_registered_connector_has_a_doc() -> None:
    _require_docs_dir()
    registered = _registered_connector_types()
    documented = {ct for ct in registered if _doc_exists(ct)}
    missing = registered - documented
    assert not missing, (
        f"Connector(s) {sorted(missing)} are registered in SourceRegistry "
        f"but have no doc at docs/connectors/. Add a setup guide at "
        f"docs/connectors/<name>.md (use the "
        f"DOC_ALIASES mapping in this test file if your filename differs "
        f"from the connector_type).\n"
        f"Path conventions: replace underscores with dashes "
        f"(e.g. usgs_earthquakes -> usgs-earthquakes.md)."
    )


def test_every_registered_connector_doc_is_in_connector_index() -> None:
    _require_docs_dir()
    index = INDEX_PATH.read_text()
    missing = sorted(
        stem
        for stem in {_expected_doc_stem(ct) for ct in _registered_connector_types()}
        # Shared guides are linked at each connector's own section.
        if f"]({stem}.md)" not in index and f"]({stem}.md#" not in index
    )
    assert not missing, (
        f"Connector docs {missing} exist but are not listed in "
        f"{INDEX_PATH.relative_to(REPO_ROOT)}. Link each registered connector "
        "from the connector index."
    )
