"""App source writes over the API return the same style review Lodge's own agent gets.

MCP and SDK clients write apps through these routes. Before this, only the
in-product app agent heard that its source departed from Lodge's theme.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.app_workspaces.ide_filesystem import canonical_package_json
from backend.modules.app_workspaces.static_analysis import FINDINGS_GUIDANCE

pytestmark = pytest.mark.integration

_BASE = "/api/app-workspaces"
_LODGE_STYLED = {
    "package.json": canonical_package_json(None, {"react": "19.2.5", "react-dom": "19.2.5"}),
    "src/main.tsx": "import './styles.css';\nimport App from './App';\n\nexport default App;\n",
    "src/App.tsx": (
        "export default function App() {\n"
        '  return <main className="board text-foreground">Goals</main>;\n'
        "}\n"
    ),
    "src/styles.css": ".board {\n  background: var(--card);\n  color: var(--foreground);\n}\n",
}
_NAVY_CSS = ".board {\n  background: #0b1220;\n  font-family: 'Inter Tight', sans-serif;\n}\n"


def _create(client: TestClient, project: Project, files: dict[str, str]) -> dict:
    response = client.post(
        _BASE,
        json={"project_id": str(project.id), "name": "Scoreboard", "source_files": files},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_a_lodge_styled_app_comes_back_without_findings(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    created = _create(admin_client, project, _LODGE_STYLED)

    assert created["source_findings"] == []
    assert created["source_findings_guidance"] is None


def test_creating_an_off_theme_app_returns_the_theme_findings_and_guidance(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    created = _create(admin_client, project, {**_LODGE_STYLED, "src/styles.css": _NAVY_CSS})

    kinds = {(f["kind"], f["path"]) for f in created["source_findings"]}
    assert ("fixed_palette_color", "src/styles.css") in kinds
    assert ("custom_font_family", "src/styles.css") in kinds
    assert created["source_findings_guidance"] == FINDINGS_GUIDANCE


def test_an_edit_that_departs_from_lodge_styling_is_told_so_in_its_result(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    created = _create(admin_client, project, _LODGE_STYLED)

    response = admin_client.patch(
        f"{_BASE}/{created['id']}",
        json={
            "expected_revision": created["revision"],
            "files_upsert": {"src/styles.css": _NAVY_CSS},
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["changed_files"] == {"src/styles.css": len(_NAVY_CSS.encode())}
    assert {f["kind"] for f in body["source_findings"]} >= {
        "fixed_palette_color",
        "custom_font_family",
    }
    assert "Lodge's default styling" in body["source_findings_guidance"]


def test_an_unchanged_write_still_reports_the_findings_already_in_the_tree(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    created = _create(admin_client, project, {**_LODGE_STYLED, "src/styles.css": _NAVY_CSS})

    response = admin_client.patch(
        f"{_BASE}/{created['id']}",
        json={
            "expected_revision": created["revision"],
            "files_upsert": {"src/styles.css": _NAVY_CSS},
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["unchanged"] is True
    assert "fixed_palette_color" in {f["kind"] for f in body["source_findings"]}


def test_embedded_domain_data_in_source_files_is_refused_on_create_and_patch(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    hardcoded_jobs = (
        "export const jobs = [\n"
        + "\n".join(
            f'  {{ title: "Coach {i}", organization: "School {i}", '
            f'url: "https://example.edu/jobs/{i}", location: "Madison, WI" }},'
            for i in range(10)
        )
        + "\n];\n"
    )
    refused_create = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "name": "Hardcoded Board",
            "source_files": {**_LODGE_STYLED, "src/jobs.ts": hardcoded_jobs},
        },
    )
    assert refused_create.status_code == 422, refused_create.text
    assert "Embedded data in app source refused" in refused_create.text
    assert "src/jobs.ts" in refused_create.text

    created = _create(admin_client, project, _LODGE_STYLED)
    refused_patch = admin_client.patch(
        f"{_BASE}/{created['id']}",
        json={
            "expected_revision": created["revision"],
            "files_upsert": {"src/jobs.ts": hardcoded_jobs},
        },
    )
    assert refused_patch.status_code == 422, refused_patch.text
    assert "Embedded data in app source refused" in refused_patch.text
    assert "listEntities" in refused_patch.text
