"""Saved model evidence binds the actor and controls that interpret its artifact."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.modules.modeling.snapshot_access import capture_version, require_run, require_version
from backend.tests.integration.access.test_model_snapshot_access import model_case
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.tabular.test_governed_table_reader import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_governed_table_reader import world as world

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("changed", ["runtime_kind", "model_task", "actor"])
def test_saved_interpretation_controls_cannot_change_after_capture(world, monkeypatch, changed):
    w = world
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, run_kind="train") as case:
        with w.as_viewer() as reader:
            run = reader.session.get(ModelRun, case.run)
            version = ModelVersion(
                model_id=case.model,
                project_id=w.f.project,
                tenant_id=w.f.tenant,
                version=1,
                state="candidate",
                runtime_kind="approved_custom",
                source_kind="training_run",
                training_run_id=run.id,
                artifact_key="bundle",
                artifact_sha256="a" * 64,
                artifact_size_bytes=1,
                manifest_key="manifest",
                manifest_sha256="b" * 64,
                environment_lock_key="environment",
                environment_lock_sha256="c" * 64,
                input_schema={},
                output_schema={},
                metrics_summary={},
                training_summary={},
                created_by=run.requested_by,
            )
            reader.session.add(version)
            reader.session.flush()
            capture_version(reader.session, version)
            require_version(reader.session, version)
            reader.session.commit()
            identity = version.id
        with Session(w.owner_engine) as owner:
            if changed == "model_task":
                owner.execute(
                    text(
                        "UPDATE model_assets SET task_type='classification',target_column='score' "
                        "WHERE id=:id"
                    ),
                    {"id": case.model},
                )
            elif changed == "runtime_kind":
                owner.execute(
                    text("UPDATE model_versions SET runtime_kind='builtin_tabular' WHERE id=:id"),
                    {"id": identity},
                )
            else:
                other = User(
                    email=f"other-model-{uuid.uuid4()}@example.test",
                    display_name="Other person",
                    tenant_id=w.f.tenant,
                )
                owner.add(other)
                owner.flush()
                owner.execute(
                    text("UPDATE model_versions SET created_by=:actor WHERE id=:id"),
                    {"id": identity, "actor": other.id},
                )
            owner.commit()
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as refused:
                require_version(reader.session, reader.session.get(ModelVersion, identity))
            assert refused.value.status_code == 403
            if changed == "model_task":
                with pytest.raises(HTTPException) as refused_run:
                    require_run(reader.session, reader.session.get(ModelRun, case.run))
                assert refused_run.value.status_code == 403
