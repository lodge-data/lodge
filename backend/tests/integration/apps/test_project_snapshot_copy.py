"""Copying a template whose tables a connector fills, and whose steps run transforms and models.

``copy_project_definition(..., with_data=True)`` freezes what the copy cannot
refresh (a connector's table, a table a retired step wrote) with the rows it
holds, drops connector steps and triggers, and carries transforms, models and
the trained versions a copied step runs, with the compute to run them under a
small cap. A copy without data still refuses a connector's table.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.storage.row_read import read_rows
from backend.models.file_asset import FileAsset
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputePolicy,
    ModelComputeProfile,
    ModelVersion,
)
from backend.models.modeling.runtime_preferences import ModelRuntimePreference
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineTrigger,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.transforms.storage import Transform
from backend.models.workspaces.app import AppWorkspace
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.projects.definition_copy import DefinitionCopyError, copy_project_definition
from backend.tests.support.definition_copy_readback import by_name, project_rows, uuids_anywhere
from backend.tests.support.definition_copy_world import Org, build_template, make_org
from backend.tests.support.frozen_copy_world import (
    ARTIFACT_BYTES,
    LOCK_BYTES,
    MANIFEST_BYTES,
    NIL_UUID,
    ORPHAN_ROWS,
    PRICE_ROWS,
    TRANSFORM_SQL,
    FrozenWorld,
    add_frozen_template_parts,
)
from backend.tests.support.self_serve_signup import configure_self_serve_signup

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


@pytest.fixture(autouse=True)
def _storage_metering_inside_the_test_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_self_serve_signup(monkeypatch)


@pytest.fixture
def template(db_session: Session) -> FrozenWorld:
    world = build_template(db_session, make_org(db_session, "Template"))
    frozen = add_frozen_template_parts(db_session, world)
    db_session.commit()
    return frozen


@pytest.fixture
def target(db_session: Session) -> Org:
    org = make_org(db_session, "Customer")
    db_session.commit()
    return org


def _copy(session: Session, world: FrozenWorld, target: Org, *, with_data: bool = True):
    report = copy_project_definition(
        session,
        source_project_id=world.base.org.project.id,
        target_project=target.project,
        actor_id=target.user.id,
        with_data=with_data,
    )
    session.commit()
    return report


def _rows(session: Session, table: DataTable) -> list[dict]:
    with tenant_scope(table.tenant_id), selected_branch_scope(None):
        return read_rows(session, table).rows


def _blob(org: Org, key: str) -> bytes:
    with project_storage_scope(org.tenant_id, org.project.id):
        return get_object_storage().get(key)


def _template_ids(session: Session, world: FrozenWorld) -> set[uuid.UUID]:
    org = world.base.org
    ids = {org.project.id, org.tenant_id, world.connector.id}
    with tenant_scope(org.tenant_id), selected_branch_scope(None):
        for model in (
            DataTable,
            FileAsset,
            TabularOntologyMapping,
            Transform,
            ModelAsset,
            ModelVersion,
            ManagedPipelineDefinition,
            AppWorkspace,
        ):
            ids.update(row.id for row in project_rows(session, model, org.project.id))
        ids.add(world.profile.id)
    return ids


def test_connector_tables_copy_frozen_with_their_rows(
    db_session: Session, template: FrozenWorld, target: Org
) -> None:
    report = _copy(db_session, template, target)

    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        tables = by_name(project_rows(db_session, DataTable, target.project.id), "display_name")
        files = project_rows(db_session, FileAsset, target.project.id)
    prices = tables["Prices"]
    assert prices.id != template.prices.id
    assert prices.connector_config_id is None
    assert prices.producer_kind is None
    assert sorted(row["ticker"] for row in _rows(db_session, prices)) == list(PRICE_ROWS["ticker"])

    # The Lodge operations monitor's rows describe the template, so its table
    # comes across with no rows.
    ops = tables["Operations review items"]
    assert ops.connector_config_id is None
    assert _rows(db_session, ops) == []

    # A step no longer in the template wrote this table: it is frozen as data.
    orphan = tables["Chest level hourly"]
    assert orphan.producer_kind is None
    assert orphan.producer_ref is None
    assert [row["level"] for row in sorted(_rows(db_session, orphan), key=lambda r: r["hour"])] == (
        list(ORPHAN_ROWS["level"])
    )

    # The connector's raw sync payload is not copied: its frozen table carries the rows.
    assert not any((row.extra_metadata or {}).get("connector_config_id") for row in files)
    assert report.created["frozen_tables"] == 3


def test_connector_steps_and_triggers_are_dropped(
    db_session: Session, template: FrozenWorld, target: Org
) -> None:
    _copy(db_session, template, target)

    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        pipelines = by_name(project_rows(db_session, ManagedPipelineDefinition, target.project.id))
        nodes = project_rows(db_session, ManagedPipelineNode, target.project.id)
        triggers = project_rows(db_session, ManagedPipelineTrigger, target.project.id)

    # A pipeline that only synced the connector has nothing left to run.
    assert "Prices sync" not in pipelines
    mixed = pipelines["Prices sync and score"]
    mixed_nodes = [node for node in nodes if node.definition_id == mixed.id]
    assert [node.node_key for node in mixed_nodes] == ["score_prices"]
    assert mixed_nodes[0].dependencies == []
    mixed_triggers = {
        trigger.trigger_key: trigger for trigger in triggers if trigger.definition_id == mixed.id
    }
    # A schedule scoped to the connector step keeps the steps left in its scope,
    # and one scoped to the connector step alone has nothing left to run.
    assert sorted(mixed_triggers) == ["by_hand", "daily_score"]
    assert mixed_triggers["daily_score"].config["target_node_keys"] == ["score_prices"]
    assert not any(node.node_type == "connector_sync" for node in nodes)
    assert not any(trigger.trigger_type.startswith("connector_") for trigger in triggers)


def test_transform_copies_published_with_a_fresh_output(
    db_session: Session, template: FrozenWorld, target: Org
) -> None:
    report = _copy(db_session, template, target)

    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        [transform] = project_rows(db_session, Transform, target.project.id)
        tables = by_name(project_rows(db_session, DataTable, target.project.id), "display_name")
        nodes = by_name(
            project_rows(db_session, ManagedPipelineNode, target.project.id), "node_key"
        )
    assert report.created["transforms"] == 1
    assert transform.id != template.transform.id
    assert transform.source_code == TRANSFORM_SQL
    assert transform.inputs == [
        {"name": "shipments", "kind": "datatable", "id": str(tables["Shipments"].id)}
    ]
    # The copy runs when its pipeline runs, not on the template's schedule.
    assert transform.schedule_cron is None
    assert transform.auto_rerun_on_upstream is False
    assert transform.published_version_id is not None
    assert transform.created_by == target.user.id
    # It writes the copied output table, which the copy carries as a table.
    assert transform.output_asset_id == tables["Supplier summary"].id
    assert nodes["summarize"].config["transform_id"] == str(transform.id)


def test_model_copies_with_its_trained_version_and_capped_compute(
    db_session: Session, template: FrozenWorld, target: Org
) -> None:
    report = _copy(db_session, template, target)

    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        [model] = project_rows(db_session, ModelAsset, target.project.id)
        [version] = project_rows(db_session, ModelVersion, target.project.id)
        nodes = by_name(
            project_rows(db_session, ManagedPipelineNode, target.project.id), "node_key"
        )
        [profile] = db_session.exec(
            select(ModelComputeProfile).where(ModelComputeProfile.tenant_id == target.tenant_id)
        ).all()
        [policy] = db_session.exec(
            select(ModelComputePolicy).where(ModelComputePolicy.tenant_id == target.tenant_id)
        ).all()
        [preference] = db_session.exec(
            select(ModelRuntimePreference).where(ModelRuntimePreference.model_id == model.id)
        ).all()
    assert (report.created["models"], report.created["model_versions"]) == (1, 1)
    assert model.id != template.model.id
    assert model.training_spec == template.model.training_spec

    assert version.model_id == model.id
    assert version.version == template.version.version
    assert (version.state, version.source_kind) == ("approved", "managed_import")
    assert version.approved_by == target.user.id
    assert version.artifact_sha256 == template.version.artifact_sha256
    for key, data in (
        (version.artifact_key, ARTIFACT_BYTES),
        (version.manifest_key, MANIFEST_BYTES),
        (version.environment_lock_key, LOCK_BYTES),
    ):
        assert key.startswith(f"models/{model.id}/")
        assert _blob(target, key) == data
    assert nodes["predict"].config["model_version_id"] == str(version.id)
    assert nodes["predict"].config["input_datatable_id"] != str(template.base.shipments.id)

    # The copy runs on the template model's hardware under the self-serve caps.
    assert profile.id != template.profile.id
    assert (profile.instance_type, profile.region, profile.hourly_rate_microusd) == (
        "Standard_DS1_v2",
        "centralus",
        73_000,
    )
    assert (
        policy.monthly_budget_microusd == settings.self_serve_model_compute_monthly_budget_microusd
    )
    assert policy.per_run_limit_microusd == settings.self_serve_model_compute_per_run_limit_microusd
    assert (policy.max_concurrent_runs, policy.max_concurrent_gpu_runs) == (1, 0)
    assert policy.allowed_profile_ids == [str(profile.id)]
    assert policy.allowed_regions == ["centralus"]
    assert preference.compute_profile_id == profile.id


def test_copy_keeps_no_template_id_and_resolves_superseded_mapping_targets(
    db_session: Session, template: FrozenWorld, target: Org
) -> None:
    template_ids = _template_ids(db_session, template)

    _copy(db_session, template, target)

    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        mappings = by_name(project_rows(db_session, TabularOntologyMapping, target.project.id))
        apps = by_name(project_rows(db_session, AppWorkspace, target.project.id))
        nodes = project_rows(db_session, ManagedPipelineNode, target.project.id)
        transforms = project_rows(db_session, Transform, target.project.id)
        tables = project_rows(db_session, DataTable, target.project.id)
    # The shipments mapping named the superseded suppliers mapping; the copy
    # names the copy of its current version.
    [relationship] = mappings["Shipments"].mapping_config["relationship_mappings"]
    assert relationship["target_mapping_id"] == str(mappings["Suppliers v2"].id)
    assert "Suppliers" not in mappings

    # The all-zero placeholder is not anyone's id and stays as it was.
    assert NIL_UUID in apps["Market board"].source_files["src/placeholder.ts"]

    content = [
        [mapping.mapping_config for mapping in mappings.values()],
        [app.source_files for app in apps.values()],
        [node.config for node in nodes],
        [[row.inputs, row.operation_config, row.source_code] for row in transforms],
        [table.source_filename for table in tables],
    ]
    assert not uuids_anywhere(content) & template_ids


def test_copy_without_data_still_refuses_a_connector_table(
    db_session: Session, template: FrozenWorld, target: Org
) -> None:
    with pytest.raises(DefinitionCopyError, match="copy the template with its data"):
        _copy(db_session, template, target, with_data=False)


def test_model_on_a_self_hosted_machine_refuses_the_copy(
    db_session: Session, template: FrozenWorld, target: Org
) -> None:
    with tenant_scope(template.base.org.tenant_id):
        profile = db_session.get(ModelComputeProfile, template.profile.id)
        profile.provider = "self_hosted"
        db_session.add(profile)
        db_session.commit()

    with pytest.raises(DefinitionCopyError, match="self-hosted machine"):
        _copy(db_session, template, target)


def test_unapproved_model_version_refuses_the_copy(
    db_session: Session, template: FrozenWorld, target: Org
) -> None:
    with tenant_scope(template.base.org.tenant_id):
        version = db_session.get(ModelVersion, template.version.id)
        version.state = "candidate"
        db_session.add(version)
        db_session.commit()

    with pytest.raises(DefinitionCopyError, match="not approved"):
        _copy(db_session, template, target)
