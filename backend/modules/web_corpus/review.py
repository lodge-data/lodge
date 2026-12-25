"""Review sample export and evaluation for web corpus classifications."""

from __future__ import annotations

import json
import math
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.web_corpus import WebCorpusClassification, WebCrawlFetch
from backend.modules.object_storage.base import ObjectStorageBackend, ObjectStorageError


@dataclass(frozen=True)
class ReviewExportConfig:
    corpus_id: uuid.UUID
    output_path: Path
    vertical: str | None = None
    classifier_key: str | None = None
    classifier_version: str | None = None
    limit: int = 200
    sampled_only: bool = True
    random_sample: bool = False
    sample_strategy: str = "lowest_confidence"


@dataclass(frozen=True)
class ReviewExportResult:
    output_path: Path
    exported_count: int


@dataclass(frozen=True)
class ReviewImportResult:
    reviewed_count: int
    missing_count: int


@dataclass(frozen=True)
class ReviewEvaluation:
    reviewed_count: int
    action_accuracy: float
    label_precision: float
    label_recall: float
    label_f1: float
    action_counts: dict[str, int]

    def as_dict(self) -> dict[str, Any]:
        return {
            "reviewed_count": self.reviewed_count,
            "action_accuracy": self.action_accuracy,
            "label_precision": self.label_precision,
            "label_recall": self.label_recall,
            "label_f1": self.label_f1,
            "action_counts": self.action_counts,
        }


def export_classification_review_sample(
    *,
    session: Session,
    storage: ObjectStorageBackend,
    config: ReviewExportConfig,
) -> ReviewExportResult:
    if config.limit < 1:
        raise ValueError("limit must be >= 1")
    strategy = _sample_strategy(config)
    rows = _review_rows(session=session, config=config, strategy=strategy)

    config.output_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with config.output_path.open("w", encoding="utf-8") as handle:
        for classification, fetch in rows:
            handle.write(
                json.dumps(
                    _review_export_row(classification, fetch, storage),
                    sort_keys=True,
                    default=str,
                )
            )
            handle.write("\n")
            count += 1
    return ReviewExportResult(output_path=config.output_path, exported_count=count)


def _review_rows(
    *,
    session: Session,
    config: ReviewExportConfig,
    strategy: str,
) -> list[tuple[WebCorpusClassification, WebCrawlFetch]]:
    if strategy == "action_stratified":
        return _action_stratified_review_rows(session=session, config=config)
    statement = _base_review_statement(config).limit(config.limit)
    if strategy == "random":
        statement = statement.order_by(func.random())
    else:
        statement = statement.order_by(
            col(WebCorpusClassification.confidence).asc(),
            col(WebCorpusClassification.classified_at).asc(),
        )
    return list(session.exec(statement).all())


def _base_review_statement(config: ReviewExportConfig):
    statement = (
        select(WebCorpusClassification, WebCrawlFetch)
        .join(WebCrawlFetch, col(WebCorpusClassification.fetch_id) == col(WebCrawlFetch.id))
        .where(WebCorpusClassification.corpus_id == config.corpus_id)
    )
    if config.vertical:
        statement = statement.where(WebCorpusClassification.vertical == config.vertical)
    if config.classifier_key:
        statement = statement.where(WebCorpusClassification.classifier_key == config.classifier_key)
    if config.classifier_version:
        statement = statement.where(
            WebCorpusClassification.classifier_version == config.classifier_version
        )
    if config.sampled_only:
        statement = statement.where(col(WebCorpusClassification.sampled_for_review).is_(True))
    return statement


def _action_stratified_review_rows(
    *,
    session: Session,
    config: ReviewExportConfig,
) -> list[tuple[WebCorpusClassification, WebCrawlFetch]]:
    action_statement = (
        select(WebCorpusClassification.action)
        .where(WebCorpusClassification.corpus_id == config.corpus_id)
        .group_by(WebCorpusClassification.action)
        .order_by(WebCorpusClassification.action)
    )
    if config.vertical:
        action_statement = action_statement.where(
            WebCorpusClassification.vertical == config.vertical
        )
    if config.classifier_key:
        action_statement = action_statement.where(
            WebCorpusClassification.classifier_key == config.classifier_key
        )
    if config.classifier_version:
        action_statement = action_statement.where(
            WebCorpusClassification.classifier_version == config.classifier_version
        )
    if config.sampled_only:
        action_statement = action_statement.where(
            col(WebCorpusClassification.sampled_for_review).is_(True)
        )
    actions = [str(action) for action in session.scalars(action_statement).all()]
    if not actions:
        return []

    per_action = max(1, math.ceil(config.limit / len(actions)))
    rows: list[tuple[WebCorpusClassification, WebCrawlFetch]] = []
    seen: set[uuid.UUID] = set()
    for action in actions:
        statement = (
            _base_review_statement(config)
            .where(WebCorpusClassification.action == action)
            .order_by(
                col(WebCorpusClassification.confidence).asc(),
                col(WebCorpusClassification.classified_at).asc(),
            )
            .limit(per_action)
        )
        for classification, fetch in session.exec(statement).all():
            if classification.id in seen:
                continue
            rows.append((classification, fetch))
            seen.add(classification.id)
            if len(rows) >= config.limit:
                return rows

    if len(rows) < config.limit:
        fill_statement = (
            _base_review_statement(config)
            .order_by(
                col(WebCorpusClassification.confidence).asc(),
                col(WebCorpusClassification.classified_at).asc(),
            )
            .limit(config.limit)
        )
        for classification, fetch in session.exec(fill_statement).all():
            if classification.id in seen:
                continue
            rows.append((classification, fetch))
            seen.add(classification.id)
            if len(rows) >= config.limit:
                break
    return rows


def _sample_strategy(config: ReviewExportConfig) -> str:
    if config.random_sample:
        return "random"
    strategy = config.sample_strategy.strip().lower()
    if strategy not in {"action_stratified", "lowest_confidence", "random"}:
        raise ValueError("sample_strategy must be lowest_confidence, random, or action_stratified")
    return strategy


def import_classification_reviews(*, session: Session, input_path: Path) -> ReviewImportResult:
    reviewed = 0
    missing = 0
    for line in input_path.expanduser().read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        payload = json.loads(line)
        classification_id = uuid.UUID(str(payload["classification_id"]))
        row = session.get(WebCorpusClassification, classification_id)
        if row is None:
            missing += 1
            continue
        review = _review_payload(payload)
        row.review_status = "reviewed"
        row.reviewed_action = str(review["action"])
        row.reviewed_labels_json = _string_list(review["labels"])
        row.review_notes = str(review["notes"])
        row.reviewed_at = review["reviewed_at"]
        row.metadata_json = {
            **(row.metadata_json or {}),
            "review": {
                **review,
                "reviewed_at": review["reviewed_at"].isoformat(),
            },
        }
        session.add(row)
        reviewed += 1
    session.flush()
    return ReviewImportResult(reviewed_count=reviewed, missing_count=missing)


def evaluate_classification_reviews(
    *,
    session: Session,
    corpus_id: uuid.UUID,
    vertical: str | None = None,
    classifier_key: str | None = None,
    classifier_version: str | None = None,
) -> ReviewEvaluation:
    statement = (
        select(WebCorpusClassification)
        .where(WebCorpusClassification.corpus_id == corpus_id)
        .where(WebCorpusClassification.review_status == "reviewed")
    )
    if vertical:
        statement = statement.where(WebCorpusClassification.vertical == vertical)
    if classifier_key:
        statement = statement.where(WebCorpusClassification.classifier_key == classifier_key)
    if classifier_version:
        statement = statement.where(
            WebCorpusClassification.classifier_version == classifier_version
        )

    rows = list(session.scalars(statement).all())
    action_correct = 0
    label_tp = 0
    label_fp = 0
    label_fn = 0
    action_counts: dict[str, int] = {}
    for row in rows:
        review = _stored_review(row)
        expected_action = row.reviewed_action or str(review.get("action") or "")
        if row.action == expected_action:
            action_correct += 1
        action_counts[row.action] = action_counts.get(row.action, 0) + 1
        expected_labels = set(row.reviewed_labels_json or _string_list(review.get("labels")))
        predicted_labels = set(_string_list(row.labels_json))
        if expected_labels:
            label_tp += len(predicted_labels & expected_labels)
            label_fp += len(predicted_labels - expected_labels)
            label_fn += len(expected_labels - predicted_labels)

    precision = label_tp / (label_tp + label_fp) if label_tp + label_fp else 0.0
    recall = label_tp / (label_tp + label_fn) if label_tp + label_fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    reviewed_count = len(rows)
    return ReviewEvaluation(
        reviewed_count=reviewed_count,
        action_accuracy=action_correct / reviewed_count if reviewed_count else 0.0,
        label_precision=precision,
        label_recall=recall,
        label_f1=f1,
        action_counts=action_counts,
    )


def _review_export_row(
    classification: WebCorpusClassification,
    fetch: WebCrawlFetch,
    storage: ObjectStorageBackend,
) -> dict[str, Any]:
    return {
        "classification_id": str(classification.id),
        "fetch_id": str(fetch.id),
        "url": fetch.final_url or fetch.requested_url,
        "title": fetch.title,
        "vertical": classification.vertical,
        "predicted_action": classification.action,
        "predicted_labels": classification.labels_json,
        "confidence": classification.confidence,
        "scores": classification.scores_json,
        "reasons": classification.reasons_json,
        "snippet": _snippet(fetch, storage),
        "reviewed_action": "",
        "reviewed_labels": [],
        "review_notes": "",
    }


def _snippet(fetch: WebCrawlFetch, storage: ObjectStorageBackend) -> str:
    if not fetch.markdown_blob_key:
        return ""
    try:
        text = storage.get(fetch.markdown_blob_key).decode("utf-8", errors="replace")
    except ObjectStorageError:
        return ""
    return " ".join(text[:2_000].split())


def _review_payload(payload: dict[str, Any]) -> dict[str, Any]:
    action = str(payload.get("reviewed_action") or payload.get("action") or "").strip()
    if not action:
        raise ValueError("reviewed_action is required")
    return {
        "action": action,
        "labels": _string_list(payload.get("reviewed_labels") or payload.get("labels")),
        "notes": str(payload.get("review_notes") or payload.get("notes") or "").strip(),
        "reviewed_at": utcnow(),
        "source": "web_corpus_review_jsonl",
    }


def _stored_review(row: WebCorpusClassification) -> dict[str, Any]:
    review = (row.metadata_json or {}).get("review")
    return review if isinstance(review, dict) else {}


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list | tuple):
        return [str(value)]
    return [str(item).strip() for item in value if str(item).strip()]
