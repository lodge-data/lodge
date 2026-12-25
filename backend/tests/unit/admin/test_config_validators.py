"""Tests for Pydantic settings validators (part of the SSO scoping
work). These pin user-protective config-load behavior — invalid
configurations must fail fast at startup rather than silently breaking
sign-ins later."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.config import Settings
from backend.config.platform import (
    basemap_tile_encodings_from_environ,
    basemap_tile_max_zooms_from_environ,
    basemap_tile_sizes_from_environ,
    basemap_tile_templates_from_environ,
)

pytestmark = pytest.mark.unit


def test_self_serve_has_no_lodge_paid_model_settings() -> None:
    # Self-serve tenants bring their own AI; there is no included model to configure.
    assert not [name for name in Settings.model_fields if name.startswith("self_serve_free_")]


def test_self_serve_public_url_rejects_csp_directive_injection() -> None:
    with pytest.raises(ValidationError, match="absolute HTTPS URL"):
        Settings(
            _env_file=None,
            self_serve_signup_public_url="https://joinlodge.com; form-action *",
        )


class TestOidcAllowlistValidator:
    def test_blank_only_email_allowlist_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(oidc_allowed_email_domains=[""])
        assert "blank entries" in str(exc.value)

    def test_whitespace_only_email_allowlist_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(oidc_allowed_email_domains=["  ", "\t"])
        assert "blank entries" in str(exc.value)

    def test_blank_only_hd_allowlist_rejected(self):
        with pytest.raises(ValidationError):
            Settings(oidc_allowed_google_hd=[""])

    def test_blank_only_groups_allowlist_rejected(self):
        with pytest.raises(ValidationError):
            Settings(oidc_allowed_groups=[""])


class TestOidcGroupsClaimValidator:
    def test_blank_groups_claim_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(oidc_groups_claim="")
        assert "non-empty" in str(exc.value)

    def test_whitespace_groups_claim_rejected(self):
        with pytest.raises(ValidationError):
            Settings(oidc_groups_claim="   ")

    def test_custom_claim_path_accepted(self):
        s = Settings(oidc_groups_claim="https://example.com/groups")
        assert s.oidc_groups_claim == "https://example.com/groups"

    def test_empty_list_accepted(self):
        # Empty list is the documented "allow all" sentinel and must
        # remain accepted — only blank-only-non-empty is the trap.
        s = Settings(oidc_allowed_email_domains=[], oidc_allowed_google_hd=[])
        assert s.oidc_allowed_email_domains == []
        assert s.oidc_allowed_google_hd == []

    def test_mixed_blank_and_real_entries_accepted(self):
        # Stray whitespace in a comma-paste shouldn't reject the whole
        # list — only the all-blank case is the trap.
        s = Settings(oidc_allowed_email_domains=["acme.com", ""])
        assert s.oidc_allowed_email_domains == ["acme.com", ""]


# Sentinel string that satisfies the validator without looking like a
# real secret. Starts with "sentinel-" so a future grep for token-
# shaped strings or a GitGuardian sweep doesn't flag it as a leaked
# credential.
_VALID_TEST_SECRET = "sentinel-dummy-secret-key-not-for-production-use-only-fixture"


class TestSecretKeyValidator:
    """Pin the unconditional ``secret_key`` validation — the previous
    guard lived in ``backend.main.lifespan`` gated on ``debug=False``,
    leaving a debug-mode staging or VPN-exposed dev box happy to sign
    JWTs with an empty key. Validation now lives on the Settings
    field itself so every Settings load (api, worker, scheduler,
    alembic) refuses to boot without a real secret.
    """

    def test_empty_secret_key_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(secret_key="")
        assert "LODGE_SECRET_KEY" in str(exc.value)

    def test_default_dev_placeholder_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(secret_key="dev-only-not-for-production")
        assert "LODGE_SECRET_KEY" in str(exc.value)

    def test_change_me_placeholder_rejected(self):
        with pytest.raises(ValidationError):
            Settings(secret_key="change-me-in-production")

    def test_former_core_compose_default_rejected(self):
        # Long enough to pass the length floor, but published with the repo.
        with pytest.raises(ValidationError):
            Settings(secret_key="lodge-core-local-dev-secret-rotate-before-production-use")

    def test_short_random_key_rejected(self):
        # 31 chars — one below the minimum. Even fully random keys
        # below the floor are rejected because HS256/384/512 needs
        # at least 32 bytes of entropy to resist offline brute force.
        with pytest.raises(ValidationError) as exc:
            Settings(secret_key="x" * 31)
        assert "32 graphical characters" in str(exc.value)

    def test_minimum_length_accepted(self):
        # Exactly the floor — passes.
        s = Settings(secret_key="x" * 32)
        assert s.secret_key == "x" * 32

    def test_strong_key_accepted(self):
        s = Settings(secret_key=_VALID_TEST_SECRET)
        assert s.secret_key == _VALID_TEST_SECRET

    def test_zwsp_only_rejected(self):
        # Regression: a key composed entirely of zero-width spaces
        # (U+200B, category Cf) used to slip past — not in the
        # frozenset and ``len() >= 32``. The validator now filters
        # Cf/Cc/Zs codepoints before checking, so a key of 64 ZWSPs
        # collapses to "" and the weak-key set rejects it.
        zwsp = chr(0x200B)
        with pytest.raises(ValidationError) as exc:
            Settings(secret_key=zwsp * 64)
        assert "LODGE_SECRET_KEY" in str(exc.value)

    def test_nbsp_only_rejected(self):
        # Non-breaking spaces (U+00A0) are category Zs — same
        # treatment as zero-width spaces.
        nbsp = chr(0x00A0)
        with pytest.raises(ValidationError) as exc:
            Settings(secret_key=nbsp * 64)
        assert "LODGE_SECRET_KEY" in str(exc.value)

    def test_short_padded_with_invisible_chars_rejected(self):
        # 16 real chars + 16 zero-width spaces. Raw length 32, but
        # only 16 graphical — must be rejected.
        zwsp = chr(0x200B)
        padded = "x" * 16 + zwsp * 16
        with pytest.raises(ValidationError) as exc:
            Settings(secret_key=padded)
        assert "32 graphical characters" in str(exc.value)

    def test_padded_weak_key_rejected(self):
        # A weak placeholder padded with whitespace: NFKC + Zs filter
        # collapses back to the placeholder, frozenset catches it.
        with pytest.raises(ValidationError) as exc:
            Settings(secret_key="   change-me-in-production   ")
        assert "LODGE_SECRET_KEY" in str(exc.value)


class TestAuthSigningKeyValidator:
    def test_unset_key_preserves_legacy_auth_signing(self):
        settings = Settings(secret_key=_VALID_TEST_SECRET)
        assert settings.auth_signing_key is None
        assert settings.effective_auth_signing_key == _VALID_TEST_SECRET

    def test_configured_key_is_used_for_auth_signing(self):
        auth_key = "sentinel-dedicated-auth-signing-key-for-test-only"
        settings = Settings(
            secret_key=_VALID_TEST_SECRET,
            auth_signing_key=auth_key,
        )
        assert settings.effective_auth_signing_key == auth_key

    def test_short_key_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(
                secret_key=_VALID_TEST_SECRET,
                auth_signing_key="short",
            )
        assert "LODGE_AUTH_SIGNING_KEY" in str(exc.value)

    def test_key_must_differ_from_application_secret(self):
        with pytest.raises(ValidationError) as exc:
            Settings(
                secret_key=_VALID_TEST_SECRET,
                auth_signing_key=_VALID_TEST_SECRET,
            )
        assert "must differ from LODGE_SECRET_KEY" in str(exc.value)


class TestRealtimeWebsocketUrlValidator:
    def test_same_origin_mode_accepted(self):
        s = Settings(realtime_hocuspocus_ws_url="same-origin")
        assert s.realtime_hocuspocus_ws_url == "same-origin"

    def test_wss_production_url_accepted(self):
        s = Settings(realtime_hocuspocus_ws_url="wss://app.example.org/realtime-collab")
        assert s.realtime_hocuspocus_ws_url == "wss://app.example.org/realtime-collab"

    def test_loopback_ws_url_accepted_for_local_dev(self):
        s = Settings(realtime_hocuspocus_ws_url="ws://localhost:1234")
        assert s.realtime_hocuspocus_ws_url == "ws://localhost:1234"

    def test_plain_ws_to_public_host_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(realtime_hocuspocus_ws_url="ws://app.example.org/realtime-collab")
        assert "Production browsers served over HTTPS will block this" in str(exc.value)

    def test_plain_ws_to_private_docker_host_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(realtime_hocuspocus_ws_url="ws://realtime:1234")
        assert "wss://<your-domain>/realtime-collab" in str(exc.value)

    def test_http_scheme_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(realtime_hocuspocus_ws_url="https://app.example.org/realtime-collab")
        assert "must be 'same-origin'" in str(exc.value)

    def test_userinfo_query_and_fragment_rejected(self):
        with pytest.raises(ValidationError):
            Settings(realtime_hocuspocus_ws_url="wss://user:pass@app.example.org/realtime-collab")
        with pytest.raises(ValidationError):
            Settings(realtime_hocuspocus_ws_url="wss://app.example.org/realtime-collab?token=x")
        with pytest.raises(ValidationError):
            Settings(realtime_hocuspocus_ws_url="wss://app.example.org/realtime-collab#x")


class TestBasemapTileCacheTierValidator:
    """The tile cache tier decides whether a cold basemap tile costs ~80 ms or
    a wide-area round trip. A typo must stop the process at config load, not
    fall through to a per-tile path whose failures are deliberately swallowed
    into a refetch and would therefore never be noticed."""

    def test_default_is_the_on_box_tier(self):
        assert Settings().basemap_tile_cache_tier == "disk"

    def test_blank_value_is_the_default_not_a_fourth_tier(self):
        assert Settings(basemap_tile_cache_tier="  ").basemap_tile_cache_tier == "disk"

    def test_known_tiers_accepted_and_normalised(self):
        assert Settings(basemap_tile_cache_tier="OBJECT_STORAGE").basemap_tile_cache_tier == (
            "object_storage"
        )
        assert Settings(basemap_tile_cache_tier="none").basemap_tile_cache_tier == "none"

    def test_unknown_tier_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(basemap_tile_cache_tier="azure")
        assert "must be 'disk', 'object_storage' or 'none'" in str(exc.value)


class TestBasemapTileTemplateValidator:
    """A deployment with a mistyped tile template must fail config load.

    The templates used to be read straight out of ``os.environ`` in the route,
    with no settings field behind them: a deployment could pass every config
    check and then have no basemap at all, and find out when an analyst opened
    the pane."""

    def test_a_valid_template_is_kept_verbatim(self):
        templates = {"DARK": "https://tiles.example.com/{z}/{x}/{y}.png"}
        assert Settings(basemap_tile_templates=templates).basemap_tile_templates == templates

    def test_plain_http_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(basemap_tile_templates={"": "http://tiles.example.com/{z}/{x}/{y}.png"})
        assert "must be https" in str(exc.value)
        # Named by the VARIABLE the operator has to edit.
        assert "LODGE_BASEMAP_TILE_TEMPLATE" in str(exc.value)

    def test_a_missing_coordinate_placeholder_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(basemap_tile_templates={"DARK": "https://tiles.example.com/{z}/{x}.png"})
        assert "{y}" in str(exc.value)
        assert "LODGE_BASEMAP_TILE_TEMPLATE_DARK" in str(exc.value)

    def test_a_host_chosen_per_request_is_rejected(self):
        """``{s}`` and any other placeholder in the authority defeat the
        allowlist the tile route rests on: the host is not known until the
        request is built, so it cannot be checked against anything."""

        with pytest.raises(ValidationError) as exc:
            Settings(basemap_tile_templates={"": "https://{s}.tiles.example.com/{z}/{x}/{y}.png"})
        assert "subdomain rotation" in str(exc.value)
        with pytest.raises(ValidationError) as exc:
            Settings(basemap_tile_templates={"": "https://tiles-{x}.example.com/{z}/{x}/{y}.png"})
        assert "placeholder in its host" in str(exc.value)


class TestBasemapTileTemplatesFromEnviron:
    def test_the_suffix_is_the_key_and_the_generic_variable_is_the_empty_one(self):
        assert basemap_tile_templates_from_environ(
            {
                "LODGE_BASEMAP_TILE_TEMPLATE": "https://a.example.com/{z}/{x}/{y}.png",
                "LODGE_BASEMAP_TILE_TEMPLATE_DARK": "https://b.example.com/{z}/{x}/{y}.png",
                "LODGE_SECRET_KEY": "not-a-template",
            }
        ) == {
            "": "https://a.example.com/{z}/{x}/{y}.png",
            "DARK": "https://b.example.com/{z}/{x}/{y}.png",
        }

    def test_a_variable_exported_blank_configures_nothing(self):
        """That is how a deployment turns a style off. Reading it as a template
        would refuse every tile with a parse error instead."""

        assert basemap_tile_templates_from_environ({"LODGE_BASEMAP_TILE_TEMPLATE_DARK": "  "}) == {}


class TestBasemapTileShapeValidators:
    """The three facts a tile's bytes cannot state about themselves.

    Each has a failure mode that renders successfully and is wrong, which is
    why none of them is sniffed and all three fail config load rather than
    defaulting: the wrong elevation decoder draws a plausible landscape, the
    wrong tile size draws the map at the wrong scale, and a maximum zoom past
    what the proxy serves describes tiles no request can reach.
    """

    def test_an_encoding_outside_the_closed_set_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(basemap_tile_encodings={"TERRAIN": "mapbox"})
        assert "rgb" in str(exc.value) and "terrarium" in str(exc.value)
        assert "LODGE_BASEMAP_TILE_ENCODING_TERRAIN" in str(exc.value)

    def test_a_declared_encoding_is_normalised(self):
        """So an operator who wrote ``Terrarium`` gets the source they chose
        rather than a config-load failure over capitalisation."""

        assert Settings(
            basemap_tile_encodings={"TERRAIN": " Terrarium "}
        ).basemap_tile_encodings == {"TERRAIN": "terrarium"}

    def test_a_max_zoom_past_the_proxy_ceiling_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(basemap_tile_max_zooms={"TERRAIN": 22})
        assert "LODGE_BASEMAP_TILE_MAX_ZOOM_TERRAIN" in str(exc.value)

    def test_a_tile_size_that_is_not_a_slippy_size_is_rejected(self):
        with pytest.raises(ValidationError) as exc:
            Settings(basemap_tile_sizes={"TERRAIN": 384})
        assert "LODGE_BASEMAP_TILE_SIZE_TERRAIN" in str(exc.value)

    def test_the_three_families_do_not_read_each_other_s_variables(self):
        """Every prefix starts ``LODGE_BASEMAP_TILE_``, so a scan that matched
        loosely would read the template variable as a tile size and fail config
        load on a deployment that configured nothing wrong."""

        environ = {
            "LODGE_BASEMAP_TILE_TEMPLATE_TERRAIN": "https://e.example.com/{z}/{x}/{y}.png",
            "LODGE_BASEMAP_TILE_ENCODING_TERRAIN": "rgb",
            "LODGE_BASEMAP_TILE_MAX_ZOOM_TERRAIN": "15",
            "LODGE_BASEMAP_TILE_SIZE_TERRAIN": "512",
        }
        assert basemap_tile_encodings_from_environ(environ) == {"TERRAIN": "rgb"}
        assert basemap_tile_max_zooms_from_environ(environ) == {"TERRAIN": 15}
        assert basemap_tile_sizes_from_environ(environ) == {"TERRAIN": 512}
        assert basemap_tile_templates_from_environ(environ) == {
            "TERRAIN": "https://e.example.com/{z}/{x}/{y}.png"
        }

    def test_a_non_numeric_max_zoom_names_its_variable(self):
        with pytest.raises(ValueError) as exc:
            basemap_tile_max_zooms_from_environ({"LODGE_BASEMAP_TILE_MAX_ZOOM_TERRAIN": "fifteen"})
        assert "LODGE_BASEMAP_TILE_MAX_ZOOM_TERRAIN" in str(exc.value)
