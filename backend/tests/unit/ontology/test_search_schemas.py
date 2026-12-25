"""Tests for OpenSearch index schemas + bootstrap helper."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from backend.modules.assets import AssetKind
from backend.modules.search import (
    ASSET_ALIAS,
    build_asset_mapping,
    ensure_indices,
    index_name_for,
    refresh_alias,
)

pytestmark = pytest.mark.unit


class TestIndexNaming:
    def test_every_kind_gets_unique_name(self) -> None:
        names = {index_name_for(k) for k in AssetKind}
        assert len(names) == len(list(AssetKind))

    def test_names_are_prefixed(self) -> None:
        for kind in AssetKind:
            assert index_name_for(kind).startswith("lodge_asset_")


class TestMapping:
    def test_strict_dynamic_blocks_unknown_fields(self) -> None:
        body = build_asset_mapping(AssetKind.ENTITY)
        assert body["mappings"]["dynamic"] == "strict"

    def test_every_required_field_present(self) -> None:
        body = build_asset_mapping(AssetKind.DOCUMENT)
        props = body["mappings"]["properties"]
        for field in (
            "id",
            "tenant_id",
            "project_id",
            "owner_id",
            "kind",
            "tags",
            "glossary_terms",
            "quality_status",
            "name",
            "description",
            "updated_at",
            "archived_at",
        ):
            assert field in props, f"missing field {field}"

    def test_name_has_keyword_subfield_for_aggs(self) -> None:
        body = build_asset_mapping(AssetKind.DATATABLE)
        assert body["mappings"]["properties"]["name"]["fields"]["raw"]["type"] == "keyword"

    def test_updated_at_is_strict_iso(self) -> None:
        body = build_asset_mapping(AssetKind.DATATABLE)
        assert "strict_date_optional_time" in body["mappings"]["properties"]["updated_at"]["format"]

    def test_archived_at_is_strict_iso(self) -> None:
        body = build_asset_mapping(AssetKind.DATATABLE)
        assert (
            "strict_date_optional_time" in body["mappings"]["properties"]["archived_at"]["format"]
        )


class TestEnsureIndices:
    def _fresh_client(self) -> MagicMock:
        client = MagicMock()
        # Default: every index absent, no alias yet.
        client.indices.exists.return_value = False
        client.indices.exists_alias.return_value = False
        return client

    def test_creates_every_missing_index(self) -> None:
        client = self._fresh_client()
        result = ensure_indices(client)
        assert len(result.created) == len(list(AssetKind))
        assert result.already_existed == ()
        assert result.failed == ()
        # Create was called once per kind with the right body shape.
        assert client.indices.create.call_count == len(list(AssetKind))

    def test_skips_existing_indexes(self) -> None:
        client = self._fresh_client()
        client.indices.exists.return_value = True
        result = ensure_indices(client)
        assert result.created == ()
        assert len(result.already_existed) == len(list(AssetKind))
        client.indices.create.assert_not_called()
        assert client.indices.put_mapping.call_count == len(list(AssetKind))

    def test_one_failed_index_does_not_abort_others(self) -> None:
        client = self._fresh_client()
        # Alternate exists-True / exists-False + raise on create for
        # one of the absent ones.
        count = {"n": 0}

        def _exists(index: str) -> bool:
            count["n"] += 1
            return count["n"] % 2 == 0  # half exist, half don't

        client.indices.exists.side_effect = _exists
        call = {"n": 0}

        def _create(**kwargs):
            call["n"] += 1
            if call["n"] == 1:
                raise RuntimeError("boom")

        client.indices.create.side_effect = _create
        result = ensure_indices(client)
        assert len(result.failed) == 1
        # Total indexes = created + already_existed + failed.
        total = len(result.created) + len(result.already_existed) + len(result.failed)
        assert total == len(list(AssetKind))

    def test_alias_added_for_new_indexes(self) -> None:
        client = self._fresh_client()
        result = ensure_indices(client)
        client.indices.update_aliases.assert_called_once()
        body = client.indices.update_aliases.call_args.kwargs["body"]
        actions = body["actions"]
        assert len(actions) == len(list(AssetKind))
        assert all(a["add"]["alias"] == ASSET_ALIAS for a in actions)
        assert all("added" in a for a in result.alias_actions)


class TestRefreshAlias:
    def test_add_missing_remove_obsolete(self) -> None:
        client = MagicMock()
        client.indices.exists_alias.return_value = True
        # Pretend the alias currently points at one real index +
        # one stale index that no longer corresponds to any kind.
        one_real = index_name_for(AssetKind.ENTITY)
        stale = "lodge_asset_deprecated_thing"
        client.indices.get_alias.return_value = {one_real: {}, stale: {}}
        actions = refresh_alias(client)
        body = client.indices.update_aliases.call_args.kwargs["body"]
        action_items = body["actions"]
        # One remove for the stale index.
        removes = [a for a in action_items if "remove" in a]
        adds = [a for a in action_items if "add" in a]
        assert any(r["remove"]["index"] == stale for r in removes)
        # Every kind other than ENTITY should be added.
        assert len(adds) == len(list(AssetKind)) - 1
        assert any("removed" in a for a in actions)

    def test_no_change_when_aligned(self) -> None:
        client = MagicMock()
        client.indices.exists_alias.return_value = True
        current = {index_name_for(k): {} for k in AssetKind}
        client.indices.get_alias.return_value = current
        actions = refresh_alias(client)
        client.indices.update_aliases.assert_not_called()
        assert all(a.startswith("kept ") for a in actions)

    def test_get_alias_raises_falls_back_to_empty_current(self) -> None:
        # If exists_alias reports True but get_alias then fails, the
        # fallback treats "current" as empty and tries to add every
        # index. Verifies the probe-failure branch.
        client = MagicMock()
        client.indices.exists_alias.return_value = True
        client.indices.get_alias.side_effect = RuntimeError("transient 5xx")
        refresh_alias(client)
        body = client.indices.update_aliases.call_args.kwargs["body"]
        adds = [a for a in body["actions"] if "add" in a]
        assert len(adds) == len(list(AssetKind))


class TestBootstrapSkipsAliasWhenNoIndexes:
    def test_skips_alias_when_every_index_create_fails(self) -> None:
        client = MagicMock()
        client.indices.exists.return_value = False
        client.indices.create.side_effect = RuntimeError("cluster unreachable")
        from backend.modules.search import ensure_indices

        result = ensure_indices(client)
        assert len(result.failed) == len(list(AssetKind))
        assert result.created == ()
        assert result.already_existed == ()
        client.indices.update_aliases.assert_not_called()
        assert result.alias_actions == ("skipped: no live indexes",)
