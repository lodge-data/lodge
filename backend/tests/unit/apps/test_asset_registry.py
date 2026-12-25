"""Tests for the asset kind registry."""

from __future__ import annotations

import pytest
from sqlmodel import SQLModel

from backend.modules.assets import (
    AssetKind,
    AssetModule,
    all_kinds,
    get_kind,
    model_for,
    resolve_table_to_kind,
)

pytestmark = pytest.mark.unit


class TestEnumCoverage:
    def test_every_enum_member_has_a_registry_entry(self):
        registered = {info.kind for info in all_kinds()}
        missing = [k for k in AssetKind if k not in registered]
        assert not missing, f"AssetKind members without a registry entry: {missing}"

    def test_no_duplicate_kinds(self):
        kinds = [info.kind for info in all_kinds()]
        assert len(kinds) == len(set(kinds))

    def test_no_duplicate_table_names(self):
        tables = [info.table_name for info in all_kinds() if info.kind != AssetKind.ONTOLOGY_STUDIO]
        assert len(tables) == len(set(tables))


class TestMetadataShape:
    @pytest.mark.parametrize("info", all_kinds(), ids=lambda info: info.kind.value)
    def test_display_strings_present(self, info: AssetModule):
        assert info.display_name
        assert info.display_plural
        if info.kind == AssetKind.ONTOLOGY_STUDIO:
            assert info.display_name == info.display_plural == "Data Map"
        else:
            assert info.display_name != info.display_plural

    @pytest.mark.parametrize("info", all_kinds(), ids=lambda info: info.kind.value)
    def test_icon_is_nonempty(self, info: AssetModule):
        assert info.icon

    @pytest.mark.parametrize("info", all_kinds(), ids=lambda info: info.kind.value)
    def test_route_template_has_asset_id(self, info: AssetModule):
        # Every detail route must be uniquely addressable by asset id.
        assert "{asset_id}" in info.route_template

    @pytest.mark.parametrize("info", all_kinds(), ids=lambda info: info.kind.value)
    def test_project_scoped_routes_include_project(self, info: AssetModule):
        if info.is_project_scoped:
            assert "{project_id}" in info.route_template


class TestLookup:
    def test_get_kind_by_enum(self):
        info = get_kind(AssetKind.DOCUMENT)
        assert info.kind is AssetKind.DOCUMENT
        assert info.table_name == "documents"

    def test_get_kind_by_string(self):
        info = get_kind("entity")
        assert info.kind is AssetKind.ENTITY
        assert info.table_name == "entities"

    def test_get_kind_unknown_string_raises(self):
        with pytest.raises(ValueError):
            get_kind("not-a-real-kind")

    def test_resolve_table_to_kind_roundtrips(self):
        for info in all_kinds():
            if info.kind == AssetKind.ONTOLOGY_STUDIO:
                assert resolve_table_to_kind(info.table_name) is get_kind(AssetKind.MODEL_STUDIO)
            else:
                assert resolve_table_to_kind(info.table_name) is info

    def test_resolve_unknown_table_returns_none(self):
        assert resolve_table_to_kind("alembic_version") is None
        assert resolve_table_to_kind("") is None


class TestModelLoading:
    @pytest.mark.parametrize("info", all_kinds(), ids=lambda info: info.kind.value)
    def test_model_loads_and_matches_table_name(self, info: AssetModule):
        model = info.model_loader()
        assert issubclass(model, SQLModel)
        assert model.__tablename__ == info.table_name

    @pytest.mark.parametrize("info", all_kinds(), ids=lambda info: info.kind.value)
    def test_model_for_convenience_matches_loader(self, info: AssetModule):
        assert model_for(info.kind) is info.model_loader()

    @pytest.mark.parametrize("info", all_kinds(), ids=lambda info: info.kind.value)
    def test_model_carries_tenant_id(self, info: AssetModule):
        # tenant_id is universal; every registered asset
        # kind should expose it through the model.
        model = info.model_loader()
        assert "tenant_id" in model.model_fields


def test_project_studio_has_one_canonical_workspace_entry():
    from backend.core.registry.workspaces.ontology import ONTOLOGY_WORKSPACE_MODULE
    from backend.models.projects.projects import Project

    entries = [entry for entry in all_kinds() if entry.kind == AssetKind.ONTOLOGY_STUDIO]
    assert entries == [ONTOLOGY_WORKSPACE_MODULE]
    assert get_kind(AssetKind.ONTOLOGY_STUDIO) is ONTOLOGY_WORKSPACE_MODULE
    assert model_for(AssetKind.ONTOLOGY_STUDIO) is Project
    assert ONTOLOGY_WORKSPACE_MODULE.is_workspace
    assert not ONTOLOGY_WORKSPACE_MODULE.gallery_visible
    assert not ONTOLOGY_WORKSPACE_MODULE.creatable
    legacy = get_kind(AssetKind.ONTOLOGY_WORKSPACE)
    assert legacy.table_name == "ontology_workspaces"
    assert not legacy.is_workspace
