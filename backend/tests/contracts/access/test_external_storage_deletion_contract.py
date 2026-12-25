"""Every external deletion has a reviewed ownership and namespace boundary."""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
REPO_ROOT = Path(__file__).resolve().parents[4]


def test_external_storage_deletion_has_an_exact_reviewed_guard_inventory() -> None:
    """A new destructive external-store callsite requires an ownership decision."""

    purge_callers = {
        str(path.relative_to(REPO_ROOT))
        for path in (REPO_ROOT / "backend").rglob("*.py")
        if "backend/tests/" not in str(path)
        and "purge_blob_keys(" in path.read_text()
        and not str(path).endswith("backend/modules/object_storage/cleanup.py")
    }
    assert purge_callers == {
        "backend/api/files/chunked_upload.py",
        "backend/core/ops/retention.py",
        "backend/workers/documents/file_upload.py",
        "backend/modules/ontology/e2e_scale/project_cleanup.py",
    }
    # Chunked-upload staging is the one destructive callsite that is
    # deliberately branch-agnostic. It deletes keys it derived itself from
    # an upload session id, which are staging for that one session and can
    # never name a project asset, and it has to run in whatever branch the
    # upload was opened on -- so the Main-only guard the other callers
    # carry would be wrong here rather than missing. What is asserted
    # instead is that the keys really are derived.
    staging_purge = {
        "backend/api/files/chunked_upload.py",
        "backend/workers/documents/file_upload.py",
    }
    for relative_path in staging_purge:
        source = (REPO_ROOT / relative_path).read_text()
        assert "purge_blob_keys(\n            staged_part_keys(" in source or (
            "purge_blob_keys(\n                    staged_part_keys(" in source
        )
        assert "assert_main_branch_external_mutation" not in source
    for relative_path in purge_callers - staging_purge:
        assert "assert_main_branch_external_mutation" in (REPO_ROOT / relative_path).read_text()
    strict_callers = {
        str(path.relative_to(REPO_ROOT))
        for path in (REPO_ROOT / "backend").rglob("*.py")
        if "backend/tests/" not in str(path)
        and "purge_blob_keys_strict(" in path.read_text()
        and not str(path).endswith("backend/modules/object_storage/cleanup.py")
    }
    assert strict_callers == {
        "backend/core/ops/tasks/retention/upload_sessions.py",
        "backend/modules/project_branches/purge.py",
    }
    sweep = (REPO_ROOT / "backend/core/ops/tasks/retention/upload_sessions.py").read_text()
    assert re.search(r"purge_blob_keys_strict\(\s*staged_part_keys\(", sweep)
    assert "with project_storage_scope(tenant_id, project_id):" in sweep
    assert "with selected_branch_scope(branch_id):" in sweep
    purge_source = (REPO_ROOT / "backend/modules/project_branches/purge.py").read_text()
    assert "col(DataTable.project_branch_id) == branch_id" in purge_source
    assert "purge_blob_keys_strict" in purge_source

    iceberg_drop_callers = {
        str(path.relative_to(REPO_ROOT))
        for path in (REPO_ROOT / "backend").rglob("*.py")
        if "backend/tests/" not in str(path)
        and "drop_datatable_table(" in path.read_text()
        and not str(path).endswith("backend/core/tables/iceberg/writer.py")
    }
    assert iceberg_drop_callers == {
        "backend/workers/operations/project_deletions.py",
        "backend/modules/ontology/e2e_scale/project_cleanup.py",
        "backend/modules/permissions/data_access/table_storage_cleanup.py",
        "backend/modules/tenants/organization_purge.py",
    }
    reference_worker = "backend/modules/permissions/data_access/table_storage_cleanup.py"
    for relative_path in iceberg_drop_callers - {reference_worker}:
        assert "assert_main_branch_external_mutation" in (REPO_ROOT / relative_path).read_text()
    assert "_drop_datatable_relation(session, datatable)" in purge_source
    cleanup_source = (REPO_ROOT / reference_worker).read_text()
    for guard in (
        "require_system_access()",
        "progress.fence()",
        "_claim_object(",
        "state='deleting'",
    ):
        assert guard in cleanup_source

    direct_object_delete_callers = {
        str(path.relative_to(REPO_ROOT))
        for path in (REPO_ROOT / "backend").rglob("*.py")
        if "backend/tests/" not in str(path)
        and "backend/modules/object_storage/" not in str(path)
        and "backend/core/ops/backup/" not in str(path)
        and ("storage.delete(" in path.read_text() or "backend.delete(" in path.read_text())
    }
    assert direct_object_delete_callers == {
        "backend/workers/documents/file_upload.py",
        "backend/workers/operations/project_deletions.py",
        "backend/core/network/projections/binary/cache_metadata.py",
        "backend/modules/ontology/identity_resolution/runs/reset.py",
        "backend/modules/tenants/export_runner.py",
        "backend/modules/tenants/organization_purge.py",
        "backend/modules/library/transfers/archive_run.py",
        "backend/modules/tenants/data_export_expiry.py",
        "backend/workers/tenant_data_exports.py",
        "backend/workers/video_storyboards.py",
        "backend/modules/modeling/bundle_staging.py",
        reference_worker,
    }

    upload = (REPO_ROOT / "backend/workers/documents/file_upload.py").read_text()
    assert "produced_key = file.blob_key" in upload
    assert "except BaseException as error:" in upload and "if produced_key:" in upload
    # A failure after the commit started keeps the Blob unless the commit is
    # proven absent: deleting the object of a committed file would orphan it.
    assert "_file_commit_visible(" in upload
    assert "with project_storage_scope(upload.tenant_id, upload.project_id):" in upload
    assert "storage.delete(produced_key)" in upload
    assert "lock_run_for_commit" in upload and "authorize_upload(session, current)" in upload

    deletion_source = (REPO_ROOT / "backend/workers/operations/project_deletions.py").read_text()
    assert "assert_main_branch_external_mutation" in deletion_source
    assert "lock_run_for_commit" in deletion_source

    reset_source = (
        REPO_ROOT / "backend/modules/ontology/identity_resolution/runs/reset.py"
    ).read_text()
    assert "assert_main_branch_external_mutation" in reset_source

    # A whole organization is removed in four cases: failed self-serve
    # provisioning, billing retention once a canceled plan's period has run
    # out, the organization's own administrator deleting it, and an operator's
    # purge of a tenant they soft-deleted. All go
    # through organization_purge, which removes the tenant, never one project
    # branch, so it lists and deletes keys inside that tenant's own scope.
    organization_source = (REPO_ROOT / "backend/modules/tenants/organization_purge.py").read_text()
    assert "with tenant_scope(tenant_id):" in organization_source
    assert "for key in keys:\n            storage.delete(key)" in organization_source
    assert "drop_datatable_table(table, strict=True)" in organization_source
    # The scheduled purge takes only organizations their administrator deleted.
    assert "col(Tenant.purge_requested_at).is_not(None)," in organization_source
    assert 'Tenant.status == "deleted",' in organization_source
    operator_source = (REPO_ROOT / "backend/enterprise/api/admin_tenants/lifecycle.py").read_text()
    assert "purge_organization(session, tenant_id, actor_id=actor_id)" in operator_source
    assert "purge_tenant(" not in operator_source
    self_serve_source = (REPO_ROOT / "backend/modules/tenants/self_serve_managed.py").read_text()
    assert "storage.delete(" not in self_serve_source
    assert "purge_organization(session, tenant_id)" in self_serve_source
    # Retention purges only after it confirmed the plan is canceled and the
    # period ended.
    retention_source = (REPO_ROOT / "backend/modules/billing/retention.py").read_text()
    assert "storage.delete(" not in retention_source
    assert retention_source.index("tenant.canceled_at > now - RETENTION") < retention_source.index(
        "purge_organization(session, tenant_id)"
    )

    # Library transfer archives delete only objects they minted under their own
    # job's prefix: superseded uploads of the same job, the unpublished archive,
    # or a terminal job's recorded archive. No key names a project asset, and
    # the job ledger is Main-only, so no branch guard applies.
    archive_source = (REPO_ROOT / "backend/modules/library/transfers/archive_run.py").read_text()
    assert 'return f"library/transfers/{job_id}/"' in archive_source
    assert "storage.list(archive_prefix(control.job_id))" in archive_source
    assert 'key = archive_prefix(control.job_id) + str(control.lease) + ".zip"' in archive_source
    assert "if not key.startswith(archive_prefix(job_id)):" in archive_source

    # An organization data export deletes only objects it minted under its own
    # run's prefix, inside that organization's storage scope: an earlier
    # attempt's leftovers, the unpublished archive, or an expired archive. No
    # key names a project asset and the export ledger is Main-only, so no
    # branch guard applies.
    export_worker = (REPO_ROOT / "backend/workers/tenant_data_exports.py").read_text()
    export_expiry = (REPO_ROOT / "backend/modules/tenants/data_export_expiry.py").read_text()
    assert 'return f"data-exports/{run_id}/"' in export_worker
    assert "with tenant_scope(tenant_id):" in export_worker
    assert "storage.list(archive_prefix(run_id))" in export_worker
    assert 'key = f"{archive_prefix(run_id)}{lease_token}.zip"' in export_worker
    assert "with tenant_scope(run.tenant_id):" in export_expiry
    assert export_expiry.index("if not key.startswith(prefix):") < export_expiry.index(
        "storage.delete(key)"
    )

    # A published storyboard deletes only the packed blobs of the storyboard
    # rows it removed in the same transaction: earlier source blobs of the same
    # file, which nothing else references. It deletes after that commit, inside
    # Main, so a failed publish never loses the storyboard still being served.
    storyboard_worker = (REPO_ROOT / "backend/workers/video_storyboards.py").read_text()
    storyboard_store = (REPO_ROOT / "backend/modules/video_storyboards/store.py").read_text()
    assert "with selected_branch_scope(None):" in storyboard_worker
    assert "assert_main_branch_external_mutation" in storyboard_worker
    assert storyboard_worker.index("session.commit()\n    return superseded") < (
        storyboard_worker.index("storage.delete(key)")
    )
    assert "superseded = _build_and_publish(" in storyboard_worker
    assert "_delete_superseded(storyboard_id, superseded)" in storyboard_worker
    assert (
        ".where(_TABLE.c.file_id == finished.file_id, _TABLE.c.source_key != finished.source_key)"
        in (storyboard_store)
    )
    assert ".returning(_TABLE.c.blob_key)" in storyboard_store

    # Model bundle staging removes only objects the same staging call wrote: a key is noted
    # before its write, and the list is discarded only when staging itself fails. The keys
    # are content-addressed under the model, so a key found already stored (another
    # version's bytes, or a retry's) is never noted and never deleted. Lease loss keeps
    # them, because the attempt that took the job over may already be using them.
    staging = (REPO_ROOT / "backend/modules/modeling/bundle_staging.py").read_text()
    assert 'artifact_key = f"models/{model.id}/artifacts/' in staging
    assert 'manifest_key = f"models/{model.id}/manifests/' in staging
    assert staging.index("        return\n    created.append(key)") < staging.index(
        "stored = storage.put(key, payload"
    )
    assert "    except RunLeaseLost:\n" in staging
    assert staging.count("_discard(storage, created)") == 1
    assert staging.index("    except BaseException:\n        _discard(storage, created)") > (
        staging.index("    except RunLeaseLost:\n")
    )

    # The render-artifact cache is the one destructive callsite that must NOT
    # take assert_main_branch_external_mutation: it deletes blobs it minted
    # itself, and forbidding it inside a branch would forbid a branch from
    # ever recaching its own projection. The ownership proof is structural
    # instead. Every blob key is namespaced by the projection row's id, and
    # projections are branch-scoped rows, so a branch's blobs and Main's blobs
    # never share a key. Deletion is decided against a metadata row re-read
    # FOR UPDATE in the same transaction, and a superseded entry is skipped
    # whenever anything live still names its blob.
    binary_cache_source = (
        REPO_ROOT / "backend/core/network/projections/binary/cache.py"
    ).read_text()
    assert "keep=_live_blob_keys(metadata)" in binary_cache_source
    assert "with_for_update()" in binary_cache_source
    binary_keys_source = (REPO_ROOT / "backend/core/network/projections/binary/keys.py").read_text()
    assert binary_keys_source.count("network-graph-projections/") == binary_keys_source.count(
        "{projection.project_id}/{projection.id}/"
    )
