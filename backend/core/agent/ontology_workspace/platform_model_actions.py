"""Discover certified publications, then explicitly bind within consumer authority and caps."""

from backend.core.agent.provenance import provenance_marker
from backend.core.ops.audit_log import record_event
from backend.modules.modeling.publication_bindings import bind_platform_model as bind_model
from backend.modules.modeling.publication_catalog import publication_catalog
from backend.modules.modeling.publication_contracts import PlatformModelBind

from .shared import _uuid


def list_platform_models(tool, tool_input):
    with tool._session_factory() as session:
        tool._require_write_access(session, required_capability="ontology.workspace.read")
        project = tool._require_write_access(session, required_capability="model.read")
        models = publication_catalog(session, project_id=project.id, tenant_id=project.tenant_id)
        return {
            "action": "list_platform_models",
            "models": [row.model_dump(mode="json") for row in models],
            "note": (
                "Bind an available publication using one of its permitted serving profile IDs. "
                "Discovery creates no model or budget."
            ),
        }


def bind_platform_model(tool, tool_input):
    body = PlatformModelBind.model_validate(
        {
            key: tool_input[key]
            for key in ("serving_profile_id", "name", "make_default_encoder")
            if key in tool_input
        }
    )
    publication_id = _uuid(tool_input.get("publication_id"), "publication_id")
    with tool._session_factory() as session:
        tool._require_write_access(session, required_capability="ontology.workspace.administer")
        project = tool._require_write_access(session, required_capability="model.write")
        workspace = tool._anchor_workspace(session, tool_input)
        deployment = bind_model(
            session,
            project_id=project.id,
            publication_id=publication_id,
            serving_profile_id=body.serving_profile_id,
            user=tool._auth_user,
            name=body.name,
            make_default_encoder=body.make_default_encoder,
        )
        payload = {
            "publication_id": str(publication_id),
            "model_id": str(deployment.model_id),
            "model_version_id": str(deployment.model_version_id),
            "deployment_id": str(deployment.id),
            "serving_profile_id": str(body.serving_profile_id),
            "project_branch_id": (
                str(deployment.project_branch_id) if deployment.project_branch_id else None
            ),
            "make_default_encoder": body.make_default_encoder,
        }
        record_event(
            session=session,
            actor=tool._auth_user,
            event_type="model.publication.bound",
            target_type="model",
            target_id=str(deployment.model_id),
            details=payload,
            required=True,
        )
        records = tool._record_workspace_action(
            session,
            workspace,
            action="bind_platform_model",
            target_locator={"surface": "model"},
            extra={"publication_binding": payload},
        )
        if records < 1:
            raise ValueError("Model binding requires a recorded workspace action")
        session.commit()
    return provenance_marker(
        {
            "action": "bind_platform_model",
            **payload,
            "note": (
                "Select the bound model through list_resolution_contracts. "
                "M2 retrieves candidates; M3 scores pairs. Existing policy and spending caps apply."
            ),
        },
        records=records,
    )
