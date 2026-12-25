from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.web_corpus import (
    WebCorpusClassification,
    WebCrawlFetch,
    WebCrawlRun,
    WebCrawlUrl,
)
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.review import (
    ReviewExportConfig,
    export_classification_review_sample,
)
from backend.modules.web_corpus.service import create_corpus
from backend.modules.web_corpus.url import canonicalize_url

pytestmark = pytest.mark.unit


def test_review_export_can_stratify_by_predicted_action(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Review sampling corpus")
    run = WebCrawlRun(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
    )
    db_session.add(run)
    db_session.flush()
    for index, action in enumerate(
        ["materialize_document", "materialize_document", "materialize_table"]
    ):
        url = canonicalize_url(f"https://example.test/{index}")
        frontier = WebCrawlUrl(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            url=url.url,
            canonical_url=url.url,
            url_hash=url.url_hash,
            host=url.host,
            status="fetched",
        )
        db_session.add(frontier)
        db_session.flush()
        fetch = WebCrawlFetch(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            run_id=run.id,
            url_id=frontier.id,
            requested_url=url.url,
            final_url=url.url,
            final_url_hash=url.url_hash,
        )
        db_session.add(fetch)
        db_session.flush()
        db_session.add(
            WebCorpusClassification(
                tenant_id=corpus.tenant_id,
                corpus_id=corpus.id,
                project_id=corpus.project_id,
                fetch_id=fetch.id,
                url_id=frontier.id,
                classifier_key="test",
                classifier_version="v1",
                vertical="research",
                action=action,
                confidence=0.1 + index / 10,
                sampled_for_review=True,
            )
        )
    db_session.commit()

    output = tmp_path / "review.jsonl"
    result = export_classification_review_sample(
        session=db_session,
        storage=LocalFilesystemBackend(tmp_path),
        config=ReviewExportConfig(
            corpus_id=corpus.id,
            output_path=output,
            vertical="research",
            limit=2,
            sample_strategy="action_stratified",
        ),
    )
    rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]

    assert result.exported_count == 2
    assert {row["predicted_action"] for row in rows} == {
        "materialize_document",
        "materialize_table",
    }


def test_review_export_filters_classifier_version(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Review version corpus")
    run = WebCrawlRun(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
    )
    db_session.add(run)
    db_session.flush()
    for index, version in enumerate(["v1", "v2"]):
        url = canonicalize_url(f"https://example.test/version-{index}")
        frontier = WebCrawlUrl(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            url=url.url,
            canonical_url=url.url,
            url_hash=url.url_hash,
            host=url.host,
            status="fetched",
        )
        db_session.add(frontier)
        db_session.flush()
        fetch = WebCrawlFetch(
            tenant_id=corpus.tenant_id,
            corpus_id=corpus.id,
            project_id=corpus.project_id,
            run_id=run.id,
            url_id=frontier.id,
            requested_url=url.url,
            final_url=url.url,
            final_url_hash=url.url_hash,
            title=version,
        )
        db_session.add(fetch)
        db_session.flush()
        db_session.add(
            WebCorpusClassification(
                tenant_id=corpus.tenant_id,
                corpus_id=corpus.id,
                project_id=corpus.project_id,
                fetch_id=fetch.id,
                url_id=frontier.id,
                classifier_key="test",
                classifier_version=version,
                vertical="research",
                action="materialize_document",
                confidence=0.2,
                sampled_for_review=True,
            )
        )
    db_session.commit()

    output = tmp_path / "review-v2.jsonl"
    result = export_classification_review_sample(
        session=db_session,
        storage=LocalFilesystemBackend(tmp_path),
        config=ReviewExportConfig(
            corpus_id=corpus.id,
            output_path=output,
            vertical="research",
            classifier_key="test",
            classifier_version="v2",
            limit=10,
        ),
    )
    rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]

    assert result.exported_count == 1
    assert rows[0]["title"] == "v2"
