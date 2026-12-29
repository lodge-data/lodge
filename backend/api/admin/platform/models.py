import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth import require_system_admin
from backend.api.deps import apply_patch, get_or_404, get_session
from backend.core.auth.base import AuthUser
from backend.models.operations.scheduled_task_states import ScheduledTaskStateRead
from backend.models.pipelines.llm_models import (
    LLMModel,
    LLMModelCreate,
    LLMModelRead,
    LLMModelUpdate,
    model_pricing_needed,
)

router = APIRouter()

# ---- Provider + Model registry endpoints ----------------------------------


def _read(row: LLMModel, available: bool) -> LLMModelRead:
    return LLMModelRead(
        **row.model_dump(), available=available, pricing_needed=model_pricing_needed(row)
    )


class ProviderInfo(BaseModel):
    name: str
    display_name: str
    default_api_base: str
    client_type: str
    configured: bool
    api_base: Optional[str] = None  # currently effective base URL


@router.get("/providers", response_model=list[ProviderInfo])
def list_providers(
    _admin: AuthUser = Depends(require_system_admin),
) -> list[ProviderInfo]:
    """List known LLM providers and which ones have credentials configured."""
    from backend.core.llm.providers import (
        PROVIDERS,
        provider_configured,
        provider_credentials,
    )

    out: list[ProviderInfo] = []
    for name, p in PROVIDERS.items():
        _, base = provider_credentials(name)
        out.append(
            ProviderInfo(
                name=name,
                display_name=p.display_name,
                default_api_base=p.default_api_base,
                client_type=p.client_type,
                configured=provider_configured(name),
                api_base=base,
            )
        )
    return out


@router.post("/providers/{provider_name}/test")
def test_provider(
    provider_name: str,
    _admin: AuthUser = Depends(require_system_admin),
) -> dict:
    """Smoke-test a provider.

    OpenAI-compatible providers use their /models endpoint. Codex-login
    providers validate the local auth file. For URL-backed providers, validate
    the api_base against an SSRF allowlist (known providers must use their
    published hostname; the custom provider must be https + a public IP).
    Without this check, an admin who set provider_custom_api_base to a metadata
    service URL could exfiltrate cloud credentials.
    """
    import httpx

    from backend.core.llm.providers import (
        PROVIDERS,
        is_safe_provider_url,
        provider_credentials,
        provider_models_auth_headers,
    )
    from backend.core.settings.store import refresh_overrides_if_stale

    if provider_name not in PROVIDERS:
        raise HTTPException(status_code=404, detail="Unknown provider")
    if PROVIDERS[provider_name].client_type == "chatgpt_codex":
        from backend.core.llm.chatgpt_codex import (
            ChatGPTCodexAuthError,
            load_chatgpt_codex_auth,
        )

        try:
            load_chatgpt_codex_auth()
        except ChatGPTCodexAuthError as exc:
            return {"ok": False, "detail": str(exc)}
        return {
            "ok": True,
            "detail": "Codex ChatGPT login is available",
            "model_count": 1,
        }
    with get_session() as session:
        refresh_overrides_if_stale(session)
        api_key, api_base = provider_credentials(provider_name, session)
    if not api_key:
        raise HTTPException(status_code=400, detail="Provider has no api_key")
    if not api_base:
        raise HTTPException(status_code=400, detail="Provider has no api_base")

    safe, reason = is_safe_provider_url(provider_name, api_base)
    if not safe:
        raise HTTPException(
            status_code=400,
            detail=f"Refusing to test unsafe URL: {reason}",
        )

    url = f"{api_base.rstrip('/')}/models"
    try:
        with httpx.Client(timeout=10.0, follow_redirects=False) as client:
            response = client.get(
                url,
                headers=provider_models_auth_headers(provider_name, api_key),
            )
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPStatusError as exc:
        return {
            "ok": False,
            "status_code": exc.response.status_code,
            "detail": exc.response.text[:300],
        }
    except (httpx.RequestError, ValueError) as exc:
        return {"ok": False, "detail": f"{type(exc).__name__}: {str(exc)[:200]}"}
    count = (
        len(data.get("data", []))
        if isinstance(data, dict)
        else len(data)
        if isinstance(data, list)
        else 0
    )
    return {"ok": True, "model_count": count}


@router.get("/models", response_model=list[LLMModelRead])
def list_llm_models(
    only_available: bool = Query(default=False),
    _admin: AuthUser = Depends(require_system_admin),
) -> list[LLMModelRead]:
    """List all LLM models in the registry, optionally filtered to available ones."""
    from backend.core.llm.registry import list_models, model_is_available

    with get_session() as session:
        rows = list_models(session, only_available=only_available)
        return [_read(row, model_is_available(row)) for row in rows]


@router.post("/models", response_model=LLMModelRead, status_code=status.HTTP_201_CREATED)
def create_llm_model(
    body: LLMModelCreate,
    _admin: AuthUser = Depends(require_system_admin),
) -> LLMModelRead:
    """Add a custom model entry. Marked source=manual."""
    from backend.core.llm.providers import PROVIDERS
    from backend.core.llm.registry import (
        find_by_provider_and_id,
        model_is_available,
        upsert_model,
    )

    if body.provider not in PROVIDERS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown provider {body.provider!r}",
        )

    with get_session() as session:
        if find_by_provider_and_id(session, body.provider, body.model_id):
            raise HTTPException(
                status_code=409,
                detail="Model already exists for this provider",
            )
        row = upsert_model(
            session=session,
            provider=body.provider,
            model_id=body.model_id,
            display_name=body.display_name,
            context_window=body.context_window,
            input_price_per_1m=body.input_price_per_1m,
            output_price_per_1m=body.output_price_per_1m,
            supports_tools=body.supports_tools,
            supports_embedding=body.supports_embedding,
            supports_vision=body.supports_vision,
            supports_reasoning=body.supports_reasoning,
            embedding_dimensions=body.embedding_dimensions,
            client_type=body.client_type,
            source="manual",
        )
        return _read(row, model_is_available(row))


_LLM_MODEL_ALLOWED_FIELDS = {
    "display_name",
    "context_window",
    "input_price_per_1m",
    "output_price_per_1m",
    "supports_tools",
    "supports_embedding",
    "supports_vision",
    "supports_reasoning",
    "embedding_dimensions",
    "enabled",
}
# Lifecycle-only fields that don't promote a row to "manual" — toggling
# enabled shouldn't permanently exempt a fetched row from price refreshes.
_LLM_MODEL_CONTENT_FIELDS = _LLM_MODEL_ALLOWED_FIELDS - {"enabled"}


@router.patch("/models/{model_id}", response_model=LLMModelRead)
def update_llm_model(
    model_id: uuid.UUID,
    body: LLMModelUpdate,
    _admin: AuthUser = Depends(require_system_admin),
) -> LLMModelRead:
    """Update a model row. Content edits set source=manual to lock prices."""
    from backend.core.llm.registry import model_is_available

    with get_session() as session:
        row = get_or_404(session, LLMModel, model_id, detail="Model not found")
        data = body.model_dump(exclude_unset=True)
        apply_patch(row, data, allowed_fields=_LLM_MODEL_ALLOWED_FIELDS)
        # Only content edits lock the row against future refreshes.
        if any(k in _LLM_MODEL_CONTENT_FIELDS for k in data):
            row.source = "manual"
        session.add(row)
        session.commit()
        session.refresh(row)
        return _read(row, model_is_available(row))


@router.delete("/models/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_llm_model(
    model_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> None:
    """Delete a model from the registry. Builtin/fetched rows reappear on refresh."""
    with get_session() as session:
        row = get_or_404(session, LLMModel, model_id, detail="Model not found")
        session.delete(row)
        session.commit()


class ModelCatalogSyncStatus(BaseModel):
    """The sync task's schedule state, plus the change report of its latest run."""

    task: ScheduledTaskStateRead
    #: The audit event details of the latest finished run.
    last_result: Optional[dict[str, Any]] = None
    last_result_at: Optional[datetime] = None


@router.get("/models/sync", response_model=ModelCatalogSyncStatus)
def get_model_catalog_sync(
    _admin: AuthUser = Depends(require_system_admin),
) -> ModelCatalogSyncStatus:
    """The catalog sync's schedule state and its latest change report.

    The sync itself runs on a worker; Admin > Models starts it with the
    scheduled task run endpoint, which also gives it progress and cancel.
    """
    from backend.api.admin.operations.scheduled import (
        registered_scheduled_task,
        scheduled_task_read,
    )
    from backend.core.ops.tasks.system.llm_refresh import (
        MODEL_CATALOG_SYNC_EVENT,
        MODEL_CATALOG_SYNC_TASK,
    )
    from backend.models.audit.logs import AuditLog
    from backend.models.operations.scheduled_task_states import ScheduledTaskState

    task = registered_scheduled_task(MODEL_CATALOG_SYNC_TASK)
    with get_session() as session:
        event = session.exec(
            select(AuditLog)
            .where(AuditLog.event_type == MODEL_CATALOG_SYNC_EVENT)
            .order_by(col(AuditLog.created_at).desc())
            .limit(1)
        ).first()
        return ModelCatalogSyncStatus(
            task=scheduled_task_read(task, session.get(ScheduledTaskState, task.name)),
            last_result=dict(event.details) if event is not None else None,
            last_result_at=event.created_at if event is not None else None,
        )


__all__ = ["router"]
