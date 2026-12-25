"""Subject configuration now uses canonical rules; the retired administration API is absent."""

import uuid

from backend.tests.api.access.test_admin_access_api import admin as admin


def test_legacy_subject_scope_routes_are_removed(admin, project):
    for path in (f"catalog/{project.id}", "rules", "bindings", "policies", f"health/{project.id}"):
        assert admin.get(f"/api/admin/subject-scopes/{path}").status_code == 404
    for path in ("rules", "bindings", "policies"):
        assert admin.post(f"/api/admin/subject-scopes/{path}", json={}).status_code == 404
        assert (
            admin.patch(f"/api/admin/subject-scopes/{path}/{uuid.uuid4()}", json={}).status_code
            == 404
        )


def test_canonical_subject_rules_preserve_normalization_all_values_and_operations(admin, project):
    base = f"/api/admin/access/projects/{project.id}"
    dimension = admin.post(
        f"{base}/dimensions", json={"kind": "scope", "key": "student", "name": "Student"}
    )
    assert dimension.status_code == 201, dimension.text
    # The same source and selector used by migrated subject policies remains
    # editable through the canonical model; no legacy administration tables.
    definition = {
        "kind": "classification",
        "selector": {"asset_kinds": ["entity"], "entity_types": ["student"]},
        "operations": ["agent", "export"],
        "scopes": [
            {
                "dimension_id": dimension.json()["id"],
                "match": "all",
                "values": {
                    "source": "field",
                    "path": ["properties", "student_id"],
                    "identity_namespace": "plain",
                },
            }
        ],
        "markings": [],
    }
    created = admin.post(
        f"{base}/rules", json={"name": "Student subject", "definition": definition}
    )
    assert created.status_code == 201, created.text
    saved = created.json()
    assert saved["definition"]["scopes"][0]["match"] == "all"
    assert saved["definition"]["scopes"][0]["values"]["identity_namespace"] == "plain"
    assert set(saved["definition"]["operations"]) == {"agent", "export"}
    current = admin.get(f"{base}/rules").json()["rules"]
    assert (
        next(rule for rule in current if rule["id"] == saved["id"])["application"]["status"]
        == "queued"
    )
