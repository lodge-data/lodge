"""Macro test for the asset + workspace module registry.

Walks every entry in :data:`backend.modules.assets.registry._ENTRIES` and
asserts the contract is fully satisfied. The test is the n8n-style loader
gate: a module that ships without a required field, with an unresolvable
model loader, with a non-tenant-scoped table, or with a missing
workspace integration fails CI before the change can merge.
"""

from __future__ import annotations

import dataclasses
import inspect
import uuid

import pytest
from pydantic import BaseModel

from backend.core.agent.workspace_capabilities import (
    all_workspace_capabilities,
    get_capability_by_type,
)
from backend.core.publishing.base import PublishAdapter
from backend.core.registry import (
    ToolContext,
    WorkspaceMaterializationTarget,
    WorkspaceModule,
    all_workspace_modules,
    get_workspace_module_by_kind,
    get_workspace_module_by_type,
)
from backend.models.communications.conversations import WORKSPACE_KINDS
from backend.modules.assets import (
    AssetKind,
    AssetModule,
    all_kinds,
    get_kind,
)

pytestmark = pytest.mark.unit


class TestAssetDiscriminators:
    """Cover the three fields introduced for the unified registry."""

    @pytest.mark.parametrize("module", all_kinds(), ids=lambda m: m.kind.value)
    def test_creatable_is_bool(self, module: AssetModule) -> None:
        assert isinstance(module.creatable, bool)

    @pytest.mark.parametrize("module", all_kinds(), ids=lambda m: m.kind.value)
    def test_gallery_visible_is_bool(self, module: AssetModule) -> None:
        assert isinstance(module.gallery_visible, bool)

    @pytest.mark.parametrize("module", all_kinds(), ids=lambda m: m.kind.value)
    def test_is_workspace_is_bool(self, module: AssetModule) -> None:
        assert isinstance(module.is_workspace, bool)

    def test_workspace_kinds_match_known_set(self) -> None:
        expected = {
            AssetKind.DOCUMENT_WORKSPACE,
            AssetKind.NETWORK_WORKSPACE,
            AssetKind.SPREADSHEET_WORKSPACE,
            AssetKind.VIDEO_WORKSPACE,
            AssetKind.ONTOLOGY_STUDIO,
            AssetKind.APP_WORKSPACE,
            AssetKind.TRANSFORM,
            AssetKind.WORKFLOW_AUTOMATION,
            AssetKind.PUBLISHED_DATASET,
            AssetKind.MODEL_STUDIO,
        }
        actual = {m.kind for m in all_kinds() if m.is_workspace}
        assert actual == expected

    def test_published_dataset_is_not_creatable(self) -> None:
        # Publications are produced via the publish flow from another
        # workspace; they never appear in the gallery "New" menu.
        assert get_kind(AssetKind.PUBLISHED_DATASET).creatable is False

    def test_creatable_is_a_workspace_or_governed_asset(self) -> None:
        for m in all_kinds():
            if m.creatable:
                assert m.is_workspace or m.kind is AssetKind.MODEL, (
                    f"{m.kind.value} is creatable but has no registered creation surface"
                )

    def test_model_is_an_asset_not_a_workspace(self) -> None:
        model = get_kind(AssetKind.MODEL)
        assert model.creatable is True
        assert model.is_workspace is False
        assert model.route_template.endswith("/models/{asset_id}")


class TestWorkspaceModuleShape:
    """Per-workspace contract: every workspace module satisfies the
    :class:`WorkspaceModule` shape and cross-links to its peers."""

    def test_every_workspace_kind_resolves_to_a_module(self) -> None:
        ws_kinds_in_assets = {m.kind for m in all_kinds() if m.is_workspace}
        ws_modules = {m.kind for m in all_workspace_modules()}
        assert ws_kinds_in_assets == ws_modules, (
            "Every is_workspace=True asset must be a WorkspaceModule instance; "
            f"missing: {ws_kinds_in_assets - ws_modules}"
        )

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_workspace_kind_and_type_are_nonempty_strings(self, module: WorkspaceModule) -> None:
        assert isinstance(module.workspace_kind, str) and module.workspace_kind
        assert isinstance(module.workspace_type, str) and module.workspace_type

    def test_workspace_kinds_unique(self) -> None:
        kinds = [m.workspace_kind for m in all_workspace_modules()]
        assert len(kinds) == len(set(kinds))

    def test_workspace_types_unique(self) -> None:
        types_ = [m.workspace_type for m in all_workspace_modules()]
        assert len(types_) == len(set(types_))

    def test_hub_page_keys_unique(self) -> None:
        keys = [m.hub_page_key for m in all_workspace_modules()]
        assert len(keys) == len(set(keys))

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_state_schema_is_pydantic_model(self, module: WorkspaceModule) -> None:
        assert inspect.isclass(module.state_schema)
        assert issubclass(module.state_schema, BaseModel)

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_project_resolver_signature(self, module: WorkspaceModule) -> None:
        # 3 positional params: session, workspace_id, user.
        sig = inspect.signature(module.project_resolver)
        params = [
            p
            for p in sig.parameters.values()
            if p.kind
            in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        ]
        assert len(params) == 3, (
            f"{module.workspace_kind}: project_resolver must take "
            f"(session, workspace_id, user); got {[p.name for p in params]}"
        )

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_publish_adapter_factory_returns_adapter(self, module: WorkspaceModule) -> None:
        if module.publish_adapter_factory is None:
            return
        adapter = module.publish_adapter_factory()
        assert isinstance(adapter, PublishAdapter)
        # source_type matches workspace_type for adapters that have one
        # (network's adapter ships ``source_type="network"``, etc.).
        assert adapter.source_type == module.workspace_type

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_snapshot_recorder_is_callable_when_set(self, module: WorkspaceModule) -> None:
        if module.snapshot_recorder is not None:
            assert callable(module.snapshot_recorder)

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_publishable_workspaces_declare_embed_content_extractor(
        self, module: WorkspaceModule
    ) -> None:
        if module.publish_adapter_factory is None:
            return
        assert module.embed_content_extractor is not None, (
            f"{module.workspace_type} has a publish adapter but no embed extractor. "
            "Every publishable workspace must declare its public iframe payload projection "
            "on the WorkspaceModule so embeds cannot silently fall back to citation-only."
        )
        assert callable(module.embed_content_extractor)

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_materialization_targets_are_valid(self, module: WorkspaceModule) -> None:
        for target in module.materialization_targets:
            assert isinstance(target, WorkspaceMaterializationTarget)
            assert target.asset_kind in module.produced_asset_kinds
            assert target.default_mode in target.modes
            assert module.materializer_factory is not None
            assert module.mutating is True

    def test_known_mutating_workspaces_declare_materialization_targets(self) -> None:
        missing = [
            module.workspace_kind
            for module in all_workspace_modules()
            if module.mutating and not module.materialization_targets
        ]
        assert not missing, (
            "Mutating workspace modules must declare at least one registry-backed "
            f"materialization target. Missing: {missing}"
        )


class TestWorkspaceCapabilityCrossLink:
    """The agent capability registry and the workspace module registry
    must agree: every capability has a module, and every module's
    capability reference (when set) matches by ``workspace_type``."""

    def test_every_capability_has_a_workspace_module(self) -> None:
        cap_types = {c.workspace_type for c in all_workspace_capabilities()}
        module_types = {m.workspace_type for m in all_workspace_modules()}
        missing = cap_types - module_types
        assert not missing, f"WorkspaceCapability(s) without a WorkspaceModule: {missing}"

    # Publication is exempt because it is a read-only published snapshot
    # with no live editing surface the agent can drive.
    _AGENT_CAPABILITY_EXEMPT = frozenset({AssetKind.PUBLISHED_DATASET})

    def test_every_non_publication_workspace_has_agent_capability(self) -> None:
        missing = [
            module.workspace_type
            for module in all_workspace_modules()
            if module.kind not in self._AGENT_CAPABILITY_EXEMPT and module.capability is None
        ]
        assert not missing, (
            "Every registered workspace must ship registry-driven agent tools. "
            "Only publication is exempt because it is a read-only published view. "
            f"Missing capability: {missing}"
        )

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_capability_matches_workspace_type(self, module: WorkspaceModule) -> None:
        if module.capability is None:
            # Publication has no agent capability — verify lookup
            # returns None too for consistency.
            assert get_capability_by_type(module.workspace_type) is None
            return
        assert module.capability.workspace_type == module.workspace_type
        assert module.capability.workspace_kind == module.workspace_kind

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_agent_tool_factories_match_capability(self, module: WorkspaceModule) -> None:
        if module.kind in self._AGENT_CAPABILITY_EXEMPT:
            # Publication is permanently exempt; the exempt module
            # must declare *no* tools, not partial ones.
            assert module.capability is None
            assert module.query_tool_factory is None
            assert module.control_tool_factories == ()
            return

        cap = module.capability
        assert cap is not None, f"{module.workspace_type} must declare a WorkspaceCapability"
        assert cap.control_tool_names, (
            f"{module.workspace_type} must expose a build-mode control tool; "
            "agent-enabled workspaces cannot be prompt-only"
        )
        assert module.control_tool_factories, (
            f"{module.workspace_type} declares control tools but has no registry factories"
        )
        if cap.query_tool_names:
            assert module.query_tool_factory is not None, (
                f"{module.workspace_type} declares query tools but has no query factory"
            )

        def _session_factory():
            raise AssertionError("tool factories must not open a session during registration")

        table_id = uuid.uuid4()
        tool_ctx = ToolContext(
            project_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            conversation_id=uuid.uuid4(),
            session_factory=_session_factory,
            auth_user=object(),  # type: ignore[arg-type]
            active_workspace_id=str(uuid.uuid4()),
            active_workspace_kind=module.workspace_kind,
            entity_count=1,
            tables_meta=(
                {
                    "id": str(table_id),
                    "pg_table_name": "data_test",
                    "display_name": "Test table",
                    "columns": [{"name": "label", "type": "text"}],
                    "row_count": 1,
                },
            ),
        )

        if module.query_tool_factory is not None:
            query_tool = module.query_tool_factory(tool_ctx)
            assert query_tool is not None
            assert query_tool.name() in cap.query_tool_names

        control_names = []
        for factory in module.control_tool_factories:
            control_tool = factory(tool_ctx)
            assert control_tool is not None
            control_names.append(control_tool.name())
        assert set(control_names) == set(cap.control_tool_names)


# ``"document"`` is a chat seed source (you can chat over a raw
# document) but not a workspace itself — no editor, no snapshot, no
# project resolver. Listed here so the cross-link test ignores it.
_NON_WORKSPACE_CONVERSATION_SEEDS: frozenset[str] = frozenset({"document"})


class TestConversationKindCrossLink:
    """Every workspace_kind in the conversation Literal that backs an
    actual workspace asset must resolve to a WorkspaceModule."""

    def test_every_workspace_kind_resolves(self) -> None:
        for kind in WORKSPACE_KINDS:
            if kind in _NON_WORKSPACE_CONVERSATION_SEEDS:
                continue
            module = get_workspace_module_by_kind(kind)
            assert module is not None, f"WORKSPACE_KINDS contains {kind!r} with no WorkspaceModule"


class TestLineageReferences:
    """Consumed/produced asset kinds must point at registered modules."""

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_consumed_kinds_resolve(self, module: WorkspaceModule) -> None:
        all_known = {m.kind for m in all_kinds()}
        for kind in module.consumed_asset_kinds:
            assert kind in all_known

    @pytest.mark.parametrize(
        "module",
        all_workspace_modules(),
        ids=lambda m: m.workspace_kind,
    )
    def test_produced_kinds_resolve(self, module: WorkspaceModule) -> None:
        all_known = {m.kind for m in all_kinds()}
        for kind in module.produced_asset_kinds:
            assert kind in all_known


class TestLookups:
    def test_get_by_type(self) -> None:
        m = get_workspace_module_by_type("document_workspace")
        assert m is not None
        assert m.workspace_kind == "document_workspace"

    def test_get_by_kind(self) -> None:
        m = get_workspace_module_by_kind("document_workspace")
        assert m is not None
        assert m.workspace_type == "document_workspace"

    def test_unknown_returns_none(self) -> None:
        assert get_workspace_module_by_type("nope") is None
        assert get_workspace_module_by_kind("nope") is None


class TestAssetModuleShape:
    def test_dataclass_uses_kw_only(self) -> None:
        # WorkspaceModule extends AssetModule with required fields
        # (state_schema, project_resolver, ...); only kw_only=True makes
        # that possible for a frozen dataclass.
        for cls in (AssetModule, WorkspaceModule):
            non_kw_only = [f.name for f in dataclasses.fields(cls) if not f.kw_only]
            assert not non_kw_only, (
                f"{cls.__name__} must use kw_only=True; positional fields: {non_kw_only}"
            )
