"""Reusable classification filters for campaign-scoped web corpus workflows."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlmodel import col, select

from backend.models.web_corpus import WebCorpusClassification


@dataclass(frozen=True)
class ClassificationFetchFilter:
    vertical: str | None = None
    actions: tuple[str, ...] = ()
    classifier_key: str | None = None
    classifier_version: str | None = None

    def normalized(self) -> "ClassificationFetchFilter":
        actions = tuple(
            sorted({" ".join(action.lower().split()) for action in self.actions if action.strip()})
        )
        vertical = " ".join(self.vertical.lower().split()) if self.vertical else None
        classifier_key = self.classifier_key.strip() if self.classifier_key else None
        classifier_version = self.classifier_version.strip() if self.classifier_version else None
        return ClassificationFetchFilter(
            vertical=vertical or None,
            actions=actions,
            classifier_key=classifier_key or None,
            classifier_version=classifier_version or None,
        )

    @property
    def enabled(self) -> bool:
        return bool(self.vertical or self.actions or self.classifier_key or self.classifier_version)


def matching_classified_fetch_ids(corpus_id: uuid.UUID, filter_: ClassificationFetchFilter):
    normalized = filter_.normalized()
    statement = select(WebCorpusClassification.fetch_id).where(
        WebCorpusClassification.corpus_id == corpus_id
    )
    if normalized.vertical:
        statement = statement.where(WebCorpusClassification.vertical == normalized.vertical)
    if normalized.actions:
        statement = statement.where(col(WebCorpusClassification.action).in_(normalized.actions))
    if normalized.classifier_key:
        statement = statement.where(
            WebCorpusClassification.classifier_key == normalized.classifier_key
        )
    if normalized.classifier_version:
        statement = statement.where(
            WebCorpusClassification.classifier_version == normalized.classifier_version
        )
    return statement


__all__ = ["ClassificationFetchFilter", "matching_classified_fetch_ids"]
