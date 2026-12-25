"""Unit tests for the typed tenant-settings model + helpers."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from backend.modules.tenants.settings import (
    TenantSettings,
    parse_settings,
    serialize_settings,
)

pytestmark = pytest.mark.unit


class TestParse:
    def test_empty_input_round_trips_to_default(self):
        parsed = parse_settings(None)
        assert parsed == TenantSettings()
        assert parsed.feature_flags == {}
        assert parsed.max_users is None

    def test_empty_dict_round_trips_to_default(self):
        assert parse_settings({}) == TenantSettings()

    def test_description_trims_and_collapses_empty(self):
        assert parse_settings({"description": "  hello  "}).description == "hello"
        assert parse_settings({"description": "   "}).description is None
        assert parse_settings({"description": ""}).description is None

    def test_quota_zero_is_allowed(self):
        # Zero capacity is a legitimate "frozen" state, not "unlimited".
        # Distinct from None which IS unlimited. Tests guard against
        # an over-eager `gt=0` validator that would lose this distinction.
        parsed = parse_settings({"max_users": 0})
        assert parsed.max_users == 0

    def test_quota_negative_rejected(self):
        with pytest.raises(ValidationError):
            parse_settings({"max_users": -1})

    def test_unknown_top_level_key_rejected(self):
        with pytest.raises(ValidationError):
            parse_settings({"future_key": "stuff"})

    def test_unknown_flag_name_rejected(self):
        with pytest.raises(ValidationError):
            parse_settings({"feature_flags": {"BAD-NAME": True}})

    def test_flag_with_sql_injection_rejected(self):
        with pytest.raises(ValidationError):
            parse_settings({"feature_flags": {"'; DROP TABLE users--": True}})

    def test_flag_dotted_namespace_accepted(self):
        # Dotted namespaces like ingestion.parallel_uploads are
        # encouraged for grouping flags.
        parsed = parse_settings({"feature_flags": {"ingestion.parallel_uploads": True}})
        assert parsed.feature_flags == {"ingestion.parallel_uploads": True}

    def test_flag_value_must_be_bool(self):
        # str → bool is intentionally NOT coerced. Pydantic's strict
        # bool validator catches typos like "true" vs "True" before
        # they corrupt downstream branch decisions.
        with pytest.raises(ValidationError):
            parse_settings({"feature_flags": {"flag": "true"}})

    def test_flag_trailing_dot_rejected(self):
        # /security caught: a trailing dot would silently produce an
        # empty segment when callers ``flag.split(".")`` for namespace
        # routing. Regex tightened to require alphanumeric ends.
        with pytest.raises(ValidationError):
            parse_settings({"feature_flags": {"foo.": True}})

    def test_flag_trailing_underscore_rejected(self):
        with pytest.raises(ValidationError):
            parse_settings({"feature_flags": {"foo_": True}})

    def test_flag_leading_dot_rejected(self):
        with pytest.raises(ValidationError):
            parse_settings({"feature_flags": {".foo": True}})

    def test_flag_consecutive_dots_rejected(self):
        with pytest.raises(ValidationError):
            parse_settings({"feature_flags": {"foo..bar": True}})

    def test_flag_count_capped(self):
        # /security caught: unbounded dict size is a JSONB DoS vector.
        # Cap at 200; reject 201.
        too_many = {f"flag_{i}": True for i in range(201)}
        with pytest.raises(ValidationError):
            parse_settings({"feature_flags": too_many})

    def test_flag_count_at_cap_accepted(self):
        # Edge: exactly 200 should pass.
        ok = {f"flag_{i}": True for i in range(200)}
        parsed = parse_settings({"feature_flags": ok})
        assert len(parsed.feature_flags) == 200

    def test_flag_name_too_long_rejected(self):
        too_long = "a" * 65  # 65 chars, max is 64
        with pytest.raises(ValidationError):
            parse_settings({"feature_flags": {too_long: True}})


class TestSerialize:
    def test_empty_round_trips_to_empty_dict(self):
        assert serialize_settings(TenantSettings()) == {}

    def test_drops_default_fields(self):
        s = TenantSettings(description="hi")
        # max_users / max_projects / max_storage_gb / feature_flags
        # all default — they must NOT appear in the persisted JSONB.
        assert serialize_settings(s) == {"description": "hi"}

    def test_preserves_explicit_disabled_flag(self):
        # An explicit ``False`` is durable — someone may have flipped
        # a default-True flag off, and serialize must round-trip that
        # decision rather than silently dropping the row.
        s = TenantSettings(feature_flags={"some_flag": False})
        assert serialize_settings(s) == {"feature_flags": {"some_flag": False}}

    def test_drops_truly_empty_feature_flags(self):
        # Empty dict is meaningless; drop it for a compact JSONB.
        s = TenantSettings(description="hi", feature_flags={})
        assert serialize_settings(s) == {"description": "hi"}

    def test_round_trip_preserves_full_payload(self):
        original = TenantSettings(
            description="acme research",
            max_users=50,
            max_projects=10,
            max_storage_gb=500,
            feature_flags={"x.beta": True, "y.legacy": False},
        )
        round_trip = parse_settings(serialize_settings(original))
        assert round_trip == original


class TestFeatureFlagLookup:
    def test_none_tenant_returns_default(self, db_session, redis_client):  # noqa: ARG002
        from backend.modules.tenants.settings import is_feature_enabled

        assert is_feature_enabled(db_session, None, "any_flag") is False
        assert is_feature_enabled(db_session, None, "any_flag", default=True) is True

    def test_unknown_tenant_returns_default(self, db_session, redis_client):  # noqa: ARG002
        from backend.modules.tenants.settings import is_feature_enabled

        ghost = uuid.uuid4()
        assert is_feature_enabled(db_session, ghost, "any_flag") is False

    def test_returns_set_value(self, db_session, redis_client):  # noqa: ARG002
        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import is_feature_enabled

        t = Tenant(
            name="probe",
            slug="probe",
            settings_json={"feature_flags": {"x.beta": True}},
        )
        db_session.add(t)
        db_session.commit()
        assert is_feature_enabled(db_session, t.id, "x.beta") is True
        assert is_feature_enabled(db_session, t.id, "y.unset") is False
        assert is_feature_enabled(db_session, t.id, "y.unset", default=True) is True

    def test_corrupt_settings_returns_default(self, db_session, redis_client):  # noqa: ARG002
        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import is_feature_enabled

        # Bypass the validator by writing directly with a key TenantSettings
        # rejects, simulating a hand-edited row or a stale-schema migration.
        t = Tenant(
            name="corrupt",
            slug="corrupt",
            settings_json={"future_key_unknown_to_pr_154": "value"},
        )
        db_session.add(t)
        db_session.commit()
        # Must not raise; corrupt rows treated as "unknown".
        assert is_feature_enabled(db_session, t.id, "any_flag") is False

    def test_soft_deleted_tenant_returns_default(self, db_session, redis_client):  # noqa: ARG002
        from datetime import datetime, timezone

        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import is_feature_enabled

        t = Tenant(
            name="ghost",
            slug="ghost-tenant",
            status="deleted",
            deleted_at=datetime.now(timezone.utc),
            settings_json={"feature_flags": {"x.beta": True}},
        )
        db_session.add(t)
        db_session.commit()
        # Even though x.beta is technically set, soft-deleted tenants
        # should behave as if they don't exist for runtime feature gating.
        assert is_feature_enabled(db_session, t.id, "x.beta") is False


class TestQuotaLookup:
    def test_none_tenant_returns_none(self, db_session, redis_client):  # noqa: ARG002
        from backend.modules.tenants.settings import get_tenant_quota

        assert get_tenant_quota(db_session, None, "max_users") is None

    def test_unknown_quota_key_returns_none(self, db_session, redis_client):  # noqa: ARG002
        from backend.modules.tenants.settings import get_tenant_quota

        # Unknown keys must not partial-match attribute access on
        # TenantSettings (e.g. asking for ``description`` shouldn't
        # leak a string through a quota lookup).
        assert get_tenant_quota(db_session, uuid.uuid4(), "description") is None

    def test_returns_set_value(self, db_session, redis_client):  # noqa: ARG002
        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import get_tenant_quota

        t = Tenant(
            name="qprobe",
            slug="qprobe",
            settings_json={
                "max_users": 50,
                "max_storage_gb": 500,
            },
        )
        db_session.add(t)
        db_session.commit()
        assert get_tenant_quota(db_session, t.id, "max_users") == 50
        assert get_tenant_quota(db_session, t.id, "max_storage_gb") == 500
        assert get_tenant_quota(db_session, t.id, "max_projects") is None

    def test_default_on_error_for_corrupt_row(self, db_session, redis_client):  # noqa: ARG002
        # /security caught: a corrupt JSONB row silently grants
        # unlimited capacity, the OPPOSITE of what restrictive
        # quota enforcement wants. Callers that gate creation must
        # pass ``default_on_error=0`` to fail SAFE.
        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import get_tenant_quota

        t = Tenant(
            name="corrupt-quota",
            slug="corrupt-quota",
            settings_json={"future_key_unknown": "garbage"},
        )
        db_session.add(t)
        db_session.commit()

        # Default fail-soft: unlimited (None).
        assert get_tenant_quota(db_session, t.id, "max_users") is None
        # Opt-in fail-safe: 0 (no capacity).
        assert get_tenant_quota(db_session, t.id, "max_users", default_on_error=0) == 0

    def test_default_on_error_for_missing_tenant(self, db_session, redis_client):  # noqa: ARG002
        from backend.modules.tenants.settings import get_tenant_quota

        ghost = uuid.uuid4()
        assert get_tenant_quota(db_session, ghost, "max_users", default_on_error=0) == 0
        assert get_tenant_quota(db_session, ghost, "max_users") is None

    def test_effective_quota_uses_deployment_default(
        self, db_session, redis_client, monkeypatch  # noqa: ARG002
    ):
        from backend.config import settings
        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import get_effective_tenant_quota

        monkeypatch.setattr(settings, "default_max_projects", 7)
        t = Tenant(name="default-quota", slug="default-quota", settings_json={})
        db_session.add(t)
        db_session.commit()

        assert get_effective_tenant_quota(db_session, t.id, "max_projects") == 7

    def test_effective_quota_prefers_tenant_override(
        self, db_session, redis_client, monkeypatch  # noqa: ARG002
    ):
        from backend.config import settings
        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import get_effective_tenant_quota

        monkeypatch.setattr(settings, "default_max_projects", 7)
        t = Tenant(
            name="override-quota",
            slug="override-quota",
            settings_json={"max_projects": 2},
        )
        db_session.add(t)
        db_session.commit()

        assert get_effective_tenant_quota(db_session, t.id, "max_projects") == 2

    def test_effective_quota_corrupt_row_fails_closed(
        self, db_session, redis_client, monkeypatch  # noqa: ARG002
    ):
        from backend.config import settings
        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import get_effective_tenant_quota

        monkeypatch.setattr(settings, "default_max_users", 10)
        t = Tenant(
            name="effective-corrupt",
            slug="effective-corrupt",
            settings_json={"future_key_unknown": "garbage"},
        )
        db_session.add(t)
        db_session.commit()

        assert (
            get_effective_tenant_quota(
                db_session,
                t.id,
                "max_users",
                default_on_error=0,
            )
            == 0
        )


class TestUpdateSettings:
    def test_round_trip(self, db_session, redis_client):  # noqa: ARG002
        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import update_settings

        t = Tenant(name="rt", slug="rt", settings_json={})
        db_session.add(t)
        db_session.commit()

        update_settings(
            db_session,
            t.id,
            settings=TenantSettings(
                description="rt",
                max_users=10,
                feature_flags={"a.b": True},
            ),
        )
        db_session.commit()
        db_session.refresh(t)
        assert t.settings_json == {
            "description": "rt",
            "max_users": 10,
            "feature_flags": {"a.b": True},
        }

    def test_soft_deleted_rejected(self, db_session, redis_client):  # noqa: ARG002
        from datetime import datetime, timezone

        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import (
            TenantSettingsError,
            update_settings,
        )

        t = Tenant(
            name="dead",
            slug="dead",
            status="deleted",
            deleted_at=datetime.now(timezone.utc),
        )
        db_session.add(t)
        db_session.commit()

        with pytest.raises(TenantSettingsError):
            update_settings(db_session, t.id, settings=TenantSettings())
