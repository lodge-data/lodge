"""Complete managed specifications captured before a test version's first receipt."""

from backend.modules.modeling.managed_specs import (
    ManagedModelImport,
    canonical_hash,
    registration_evidence,
)


def prepare_managed_version(model, version):
    role = next(
        name
        for name in ("resolution_scorer", "entity_encoder", "entity_extractor")
        if (model.release_policy or {}).get(name, {}).get("enabled")
    )
    policy = model.release_policy[role]
    served = policy.get("served_model_id", "test-platform-model")
    model.release_policy = {
        **model.release_policy,
        role: {**policy, "served_model_id": served},
    }
    manifest = {
        "files": [
            {
                "path": version.artifact_key.rsplit("/", 1)[-1],
                "sha256": version.artifact_sha256,
                "size_bytes": version.artifact_size_bytes,
            }
        ]
    }
    lock = {"python": "3.12"}
    spec = ManagedModelImport(
        name="Reviewed test platform model",
        description="A managed artifact for governed serving regression tests.",
        role=role,
        served_model_id=served,
        version=version.version,
        artifact_key=version.artifact_key,
        artifact_sha256=version.artifact_sha256,
        artifact_size_bytes=version.artifact_size_bytes,
        runtime_identity_sha256="f" * 64,
        manifest_key=version.manifest_key,
        manifest=manifest,
        environment_lock_key=version.environment_lock_key,
        environment_lock=lock,
        input_schema=version.input_schema,
        output_schema=version.output_schema,
        metrics_summary=version.metrics_summary,
        card={
            "summary": "Reviewed fixture artifact",
            "intended_uses": ["Access regression tests"],
            "out_of_scope_uses": ["Production inference"],
            "limitations": ["No provider is invoked"],
            "ethical_considerations": [],
            "owners": ["Test operator"],
            "review_notes": "The complete fixture specification precedes its original receipt.",
            "tags": [],
        },
    )
    version.source_kind, version.training_run_id = "managed_import", None
    version.manifest_sha256 = canonical_hash(manifest)
    version.environment_lock_sha256 = canonical_hash(lock)
    version.training_summary = {
        "managed_registration": registration_evidence(
            spec.model_dump_json().encode(),
            source="test:reviewed-platform-specification",
            model_version=version.version,
            channel="production",
        )
    }
