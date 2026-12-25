"""Data-defined campaign profile helpers for web corpus workflows."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.models.web_corpus import WebCorpus
from backend.models.web_corpus.campaigns import WebCorpusCampaignProfile
from backend.modules.web_corpus.classification_filter import ClassificationFetchFilter
from backend.modules.web_corpus.classifier import (
    CLASSIFIER_KEY,
    CLASSIFIER_VERSION,
    WebCorpusClassificationConfig,
)

if TYPE_CHECKING:
    from backend.modules.web_corpus.sync import WebCorpusSyncConfig
    from backend.modules.web_corpus.table_sync import WebCorpusTableSyncConfig

_THRESHOLD_FIELDS = {
    "min_quality_score",
    "label_threshold",
    "document_threshold",
    "table_threshold",
    "noise_threshold",
    "min_action_relevance",
    "review_sample_rate",
}


@dataclass(frozen=True)
class CampaignProfileUpsertResult:
    profile: WebCorpusCampaignProfile
    created: bool


def load_campaign_profile_payload(path: Path) -> dict[str, Any]:
    payload = json.loads(path.expanduser().read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("campaign profile file must contain a JSON object")
    return payload


def upsert_campaign_profile(
    *,
    session: Session,
    corpus_id: uuid.UUID,
    payload: dict[str, Any],
) -> CampaignProfileUpsertResult:
    corpus = session.get(WebCorpus, corpus_id)
    if corpus is None:
        raise ValueError(f"web corpus {corpus_id} does not exist")
    name = _required_text(payload, "name")
    profile = session.scalars(
        select(WebCorpusCampaignProfile)
        .where(WebCorpusCampaignProfile.corpus_id == corpus.id)
        .where(WebCorpusCampaignProfile.name == name)
    ).first()
    created = profile is None
    if profile is None:
        profile = WebCorpusCampaignProfile(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            name=name,
            profile_hash="",
        )

    description = payload.get("description")
    profile.description = str(description).strip() if description else None
    profile.status = _optional_text(payload, "status", "active")
    profile.vertical = _optional_text(payload, "vertical", "general").lower()
    classifier = _mapping(payload.get("classifier"))
    profile.classifier_key = str(classifier.get("key") or CLASSIFIER_KEY)
    profile.classifier_version = str(classifier.get("version") or CLASSIFIER_VERSION)
    profile.focus_terms_json = _string_list(payload.get("focus_terms"))
    profile.negative_terms_json = _string_list(payload.get("negative_terms"))
    profile.label_terms_json = _label_terms(payload.get("label_terms"))
    profile.thresholds_json = _thresholds(payload.get("thresholds"))
    profile.crawl_config_json = _mapping(payload.get("crawl_config"))
    profile.sync_config_json = _mapping(payload.get("sync_config"))
    profile.metadata_json = _mapping(payload.get("metadata"))
    profile.profile_hash = profile_payload_hash(profile_payload(profile))
    session.add(profile)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ValueError(f"campaign profile {name!r} already exists") from exc
    return CampaignProfileUpsertResult(profile=profile, created=created)


def get_campaign_profile(
    *,
    session: Session,
    corpus_id: uuid.UUID,
    profile_id: uuid.UUID | None = None,
    name: str | None = None,
) -> WebCorpusCampaignProfile:
    if profile_id is None and not name:
        raise ValueError("profile_id or name is required")
    statement = select(WebCorpusCampaignProfile).where(
        WebCorpusCampaignProfile.corpus_id == corpus_id
    )
    if profile_id is not None:
        statement = statement.where(WebCorpusCampaignProfile.id == profile_id)
    if name:
        statement = statement.where(WebCorpusCampaignProfile.name == name)
    profile = session.scalars(statement).first()
    if profile is None:
        raise ValueError("campaign profile not found")
    return profile


def profile_payload(profile: WebCorpusCampaignProfile) -> dict[str, Any]:
    return {
        "name": profile.name,
        "description": profile.description,
        "status": profile.status,
        "vertical": profile.vertical,
        "classifier": {
            "key": profile.classifier_key,
            "version": profile.classifier_version,
        },
        "focus_terms": list(profile.focus_terms_json),
        "negative_terms": list(profile.negative_terms_json),
        "label_terms": dict(profile.label_terms_json),
        "thresholds": dict(profile.thresholds_json),
        "crawl_config": dict(profile.crawl_config_json),
        "sync_config": dict(profile.sync_config_json),
        "metadata": dict(profile.metadata_json),
    }


def profile_payload_hash(payload: dict[str, Any]) -> str:
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def classification_config_from_profile(
    profile: WebCorpusCampaignProfile,
    *,
    limit: int,
    run_id: uuid.UUID | None = None,
    random_sample: bool = False,
    force_refresh: bool = False,
) -> WebCorpusClassificationConfig:
    thresholds = dict(profile.thresholds_json)
    return WebCorpusClassificationConfig(
        vertical=profile.vertical,
        limit=limit,
        run_id=run_id,
        focus_terms=tuple(profile.focus_terms_json),
        negative_terms=tuple(profile.negative_terms_json),
        label_terms={
            str(label): tuple(_string_list(terms))
            for label, terms in profile.label_terms_json.items()
        },
        min_quality_score=_float_threshold(thresholds, "min_quality_score", 0.0),
        label_threshold=_float_threshold(thresholds, "label_threshold", 0.18),
        document_threshold=_float_threshold(thresholds, "document_threshold", 0.58),
        table_threshold=_float_threshold(thresholds, "table_threshold", 0.62),
        noise_threshold=_float_threshold(thresholds, "noise_threshold", 0.70),
        min_action_relevance=_float_threshold(thresholds, "min_action_relevance", 0.35),
        random_sample=random_sample,
        review_sample_rate=_float_threshold(thresholds, "review_sample_rate", 0.10),
        force_refresh=force_refresh,
        classifier_key=profile.classifier_key,
        classifier_version=profile.classifier_version,
        profile_id=profile.id,
        profile_name=profile.name,
        profile_hash=profile.profile_hash,
    )


def document_sync_config_from_profile(
    profile: WebCorpusCampaignProfile,
    *,
    limit: int,
    run_id: uuid.UUID | None = None,
) -> "WebCorpusSyncConfig":
    from backend.modules.web_corpus.sync import WebCorpusSyncConfig

    sync = _profile_section(profile.sync_config_json, "document")
    return WebCorpusSyncConfig(
        limit=limit,
        min_quality_score=_float_setting(sync, "min_quality_score", 0.5),
        run_id=run_id,
        focus_terms=tuple(profile.focus_terms_json),
        chunk_chars=_int_setting(sync, "chunk_chars", 6_000),
        candidate_multiplier=_int_setting(sync, "candidate_multiplier", 3),
        classification_filter=ClassificationFetchFilter(
            vertical=profile.vertical,
            actions=("materialize_document",),
            classifier_key=profile.classifier_key,
            classifier_version=profile.classifier_version,
        ),
    )


def table_sync_config_from_profile(
    profile: WebCorpusCampaignProfile,
    *,
    limit: int,
    run_id: uuid.UUID | None = None,
    refresh_extraction: bool = True,
) -> "WebCorpusTableSyncConfig":
    from backend.modules.web_corpus.table_sync import WebCorpusTableSyncConfig

    sync = _profile_section(profile.sync_config_json, "table")
    return WebCorpusTableSyncConfig(
        limit=limit,
        min_quality_score=_float_setting(sync, "min_quality_score", 0.5),
        run_id=run_id,
        focus_terms=tuple(profile.focus_terms_json),
        min_rows=_int_setting(sync, "min_rows", 2),
        min_columns=_int_setting(sync, "min_columns", 2),
        max_tables_per_fetch=_int_setting(sync, "max_tables_per_fetch", 20),
        candidate_multiplier=_int_setting(sync, "candidate_multiplier", 5),
        refresh_extraction=refresh_extraction,
        classification_filter=ClassificationFetchFilter(
            vertical=profile.vertical,
            actions=("materialize_table",),
            classifier_key=profile.classifier_key,
            classifier_version=profile.classifier_version,
        ),
    )


def _required_text(payload: dict[str, Any], key: str) -> str:
    value = str(payload.get(key) or "").strip()
    if not value:
        raise ValueError(f"{key} is required")
    return " ".join(value.split())


def _optional_text(payload: dict[str, Any], key: str, default: str) -> str:
    value = str(payload.get(key) or default).strip()
    return " ".join(value.split()) or default


def _mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return dict(value)


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list | tuple):
        raise ValueError("expected a list of strings")
    return [str(item).strip() for item in value if str(item).strip()]


def _label_terms(value: Any) -> dict[str, list[str]]:
    labels = _mapping(value)
    return {str(label).strip(): _string_list(terms) for label, terms in labels.items()}


def _thresholds(value: Any) -> dict[str, float]:
    thresholds = _mapping(value)
    unexpected = sorted(set(thresholds) - _THRESHOLD_FIELDS)
    if unexpected:
        raise ValueError(f"unknown threshold fields: {', '.join(unexpected)}")
    return {key: float(value) for key, value in thresholds.items()}


def _float_threshold(payload: dict[str, Any], key: str, default: float) -> float:
    return float(payload.get(key, default))


def _profile_section(payload: dict[str, Any], key: str) -> dict[str, Any]:
    section = payload.get(key)
    return dict(section) if isinstance(section, dict) else {}


def _float_setting(payload: dict[str, Any], key: str, default: float) -> float:
    return float(payload.get(key, default))


def _int_setting(payload: dict[str, Any], key: str, default: int) -> int:
    return int(payload.get(key, default))
