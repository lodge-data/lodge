"""The admin portability exception has a frozen, credential-free projection."""

import ast
import json
from pathlib import Path

from backend.modules.compliance.tenant_export import TENANT_EXPORT_MANIFEST
from backend.modules.compliance.user_export import EXPORT_MANIFEST

ROOT = Path(__file__).parents[3]
CREDENTIAL_COLUMNS = {
    "hashed_password",
    "external_id",
    "key_hash",
    "secret",
    "auth_token_encrypted",
    "ciphertext",
    "token_hash",
    "access_token",
    "refresh_token",
    "verification_token",
}


def test_admin_projection_matches_both_manifests_without_credentials():
    frozen = json.loads((ROOT / "migrations/sql/0738_admin_export_manifest.json").read_text())
    expected = []
    for mode, manifest in (("user", EXPORT_MANIFEST), ("tenant", TENANT_EXPORT_MANIFEST)):
        for position, spec in enumerate(manifest):
            mapped = {
                prop.columns[0].name: prop.key
                for prop in spec.model.__mapper__.column_attrs
                if prop.key in spec.model.model_fields
            }
            expected.append(
                {
                    "mode": mode,
                    "position": position,
                    "label": spec.label,
                    "table_name": spec.model.__tablename__,
                    "filter_column": spec.column,
                    "columns": [
                        column.name
                        for column in spec.model.__table__.columns
                        if column.name in mapped
                        and column.name not in spec.exclude | CREDENTIAL_COLUMNS
                    ],
                    "aliases": {
                        column: key
                        for column, key in mapped.items()
                        if column != key and column not in spec.exclude | CREDENTIAL_COLUMNS
                    },
                    "has_tenant": "tenant_id" in spec.model.__table__.columns,
                    "query_kind": "messages" if spec.custom_query else "direct",
                }
            )
    assert frozen == expected
    for entry in frozen:
        assert not CREDENTIAL_COLUMNS.intersection(entry["columns"])
        assert "has_policy_carrier" not in entry["columns"]
        assert entry["query_kind"] != "messages" or (entry["mode"], entry["table_name"]) == (
            "user",
            "messages",
        )


def test_disclosure_routes_require_audit_and_use_the_signed_receiver():
    for module, names in (
        ("api/admin_compliance/routes.py", {"export_user_data", "export_tenant_data"}),
        ("api/admin_backups/__init__.py", {"download_backup"}),
    ):
        tree = ast.parse((ROOT / module).read_text())
        functions = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef)
        }
        for name in names:
            calls = [node for node in ast.walk(functions[name]) if isinstance(node, ast.Call)]
            audits = [
                call
                for call in calls
                if isinstance(call.func, ast.Name) and call.func.id == "record_event"
            ]
            assert len(audits) == 1
            assert any(
                keyword.arg == "required"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is True
                for keyword in audits[0].keywords
            )
            if name.startswith("export_"):
                assert any(
                    isinstance(call.func, ast.Name) and call.func.id == "build_admin_export"
                    for call in calls
                )


def test_admin_export_omits_only_internal_message_replay_keys():
    from backend.migrations.model_serving_schema_custody import admin_export_definition
    from backend.models.communications.conversations import INTERNAL_MESSAGE_METADATA_KEYS

    sql = admin_export_definition()
    keys = ",".join(f"''{key}''" for key in sorted(INTERNAL_MESSAGE_METADATA_KEYS))
    assert f"ARRAY[{keys}]::text[]" in sql
    assert "section.table_name='messages' AND column_name='metadata'" in sql
