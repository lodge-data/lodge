"""Creating an app with its own package.json pins the packages that package.json names.

Before, a create kept Lodge's React-only defaults whatever the package.json said, so
the first build resolved every other package unpinned and could run out of memory,
while the same source saved by an update built fine.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration

_BASE = "/api/app-workspaces"
_MAIN = """import { createRoot } from 'react-dom/client';
import App from './App';
createRoot(document.getElementById('root')!).render(<App />);
"""
_APP = "export default function App() { return <main>Hi</main>; }\n"


def _source(package: object) -> dict[str, str]:
    return {
        "package.json": package if isinstance(package, str) else json.dumps(package),
        "src/main.tsx": _MAIN,
        "src/App.tsx": _APP,
    }


def test_a_created_app_takes_its_dependencies_from_its_package_json(
    admin_client: TestClient, project: Project
) -> None:
    declared = {"react": "19.3.1", "react-dom": "19.3.1", "recharts": "3.10.1"}

    response = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "name": "Charted",
            "source_files": _source({"name": "charted", "dependencies": declared}),
        },
    )

    assert response.status_code == 201, response.text
    created = admin_client.get(f"{_BASE}/{response.json()['id']}").json()
    assert created["dependencies"] == declared
    package = json.loads(created["source_files"]["package.json"])
    assert package["dependencies"] == declared
    assert package["name"] == "charted"


def test_explicit_dependencies_still_win_over_package_json(
    admin_client: TestClient, project: Project
) -> None:
    explicit = {"react": "19.2.5", "react-dom": "19.2.5"}

    response = admin_client.post(
        _BASE,
        json={
            "project_id": str(project.id),
            "name": "Explicit",
            "source_files": _source({"dependencies": {"react": "19.3.1"}}),
            "dependencies": explicit,
        },
    )

    assert response.status_code == 201, response.text
    created = admin_client.get(f"{_BASE}/{response.json()['id']}").json()
    assert created["dependencies"] == explicit


@pytest.mark.parametrize(
    "package",
    ["{not json", json.dumps(["react"]), json.dumps({"dependencies": ["react"]})],
    ids=["invalid-json", "not-an-object", "dependencies-not-an-object"],
)
def test_a_create_with_a_broken_package_json_is_refused_with_the_reason(
    admin_client: TestClient, project: Project, package: str
) -> None:
    response = admin_client.post(
        _BASE,
        json={"project_id": str(project.id), "name": "Broken", "source_files": _source(package)},
    )

    assert response.status_code == 422
    assert "package.json" in json.dumps(response.json()["detail"])
