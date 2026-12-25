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
from backend.modules.web_corpus.campaign_profile import (
    classification_config_from_profile,
    document_sync_config_from_profile,
    upsert_campaign_profile,
)
from backend.modules.web_corpus.campaign_run import (
    CampaignWorkflowConfig,
    run_campaign_workflow,
)
from backend.modules.web_corpus.quality_gate import (
    WebCorpusQualityGateConfig,
    evaluate_quality_gate,
)
from backend.modules.web_corpus.reporting import build_web_corpus_report
from backend.modules.web_corpus.review import (
    ReviewExportConfig,
    evaluate_classification_reviews,
    export_classification_review_sample,
    import_classification_reviews,
)
from backend.modules.web_corpus.service import create_corpus
from backend.modules.web_corpus.sync import sync_corpus_documents
from backend.modules.web_corpus.url import canonicalize_url
from backend.scripts.web.web_corpus_export import _package_metadata

pytestmark = pytest.mark.unit


def test_campaign_profile_persists_generic_vertical_terms(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Profile corpus")
    result = upsert_campaign_profile(
        session=db_session,
        corpus_id=corpus.id,
        payload={
            "name": "astronomy-observations",
            "vertical": "astronomy",
            "focus_terms": ["quasar", "spectroscopy"],
            "negative_terms": ["horoscope"],
            "label_terms": {"observation_table": ["particle", "magnitude"]},
            "thresholds": {"table_threshold": 0.2, "min_action_relevance": 0.08},
        },
    )
    db_session.commit()
    db_session.refresh(result.profile)

    config = classification_config_from_profile(
        result.profile,
        limit=25,
        run_id=None,
    ).normalized()

    assert result.created is True
    assert result.profile.profile_hash
    assert config.vertical == "astronomy"
    assert config.focus_terms == ("quasar", "spectroscopy")
    assert config.negative_terms == ("horoscope",)
    assert set(config.label_terms["observation_table"]) == {"particle", "magnitude"}
    assert config.profile_name == "astronomy-observations"


def test_review_export_import_and_evaluation(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Review corpus")
    canonical = canonicalize_url("https://example.test/observations")
    run = WebCrawlRun(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        max_pages=1,
    )
    url = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        url=canonical.url,
        canonical_url=canonical.url,
        url_hash=canonical.url_hash,
        host=canonical.host,
    )
    db_session.add(run)
    db_session.add(url)
    db_session.flush()

    storage = LocalFilesystemBackend(tmp_path)
    storage.put(
        "review/page.md",
        b"# Quasar observations\n\nSpectroscopy release with a source table.",
        content_type="text/markdown",
    )
    fetch = WebCrawlFetch(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        run_id=run.id,
        url_id=url.id,
        requested_url=canonical.url,
        final_url=canonical.url,
        status="success",
        status_code=200,
        title="Quasar observations",
        markdown_blob_key="review/page.md",
        quality_score=0.88,
    )
    db_session.add(fetch)
    db_session.flush()

    classification = WebCorpusClassification(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        fetch_id=fetch.id,
        url_id=url.id,
        classifier_key="web_corpus_page_classifier",
        classifier_version="profile_terms_v1",
        vertical="astronomy",
        action="materialize_document",
        confidence=0.91,
        relevance_score=0.8,
        document_score=0.9,
        table_score=0.1,
        noise_score=0.0,
        quality_score=0.88,
        labels_json=["astronomy"],
        scores_json={"relevance": 0.8},
        reasons_json=["high_document_score"],
        sampled_for_review=True,
    )
    db_session.add(classification)
    db_session.commit()
    db_session.refresh(classification)

    export_path = tmp_path / "sample.jsonl"
    export_result = export_classification_review_sample(
        session=db_session,
        storage=storage,
        config=ReviewExportConfig(corpus_id=corpus.id, output_path=export_path, limit=10),
    )
    row = json.loads(export_path.read_text(encoding="utf-8"))
    row["reviewed_action"] = "materialize_document"
    row["reviewed_labels"] = ["astronomy"]
    export_path.write_text(json.dumps(row) + "\n", encoding="utf-8")

    import_result = import_classification_reviews(session=db_session, input_path=export_path)
    evaluation = evaluate_classification_reviews(session=db_session, corpus_id=corpus.id)
    db_session.refresh(classification)

    assert export_result.exported_count == 1
    assert row["snippet"].startswith("# Quasar observations")
    assert import_result.reviewed_count == 1
    assert import_result.missing_count == 0
    assert classification.reviewed_action == "materialize_document"
    assert classification.reviewed_labels_json == ["astronomy"]
    assert classification.reviewed_at is not None
    assert evaluation.reviewed_count == 1
    assert evaluation.action_accuracy == 1.0
    assert evaluation.label_precision == 1.0
    assert evaluation.label_recall == 1.0


def test_profile_document_sync_uses_classifier_action_filter(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Filtered sync corpus")
    profile_result = upsert_campaign_profile(
        session=db_session,
        corpus_id=corpus.id,
        payload={
            "name": "generic-research",
            "vertical": "research",
            "focus_terms": ["dataset"],
            "thresholds": {"min_quality_score": 0.1},
        },
    )
    canonical = canonicalize_url("https://example.test/dataset")
    run = WebCrawlRun(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        max_pages=1,
    )
    url = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        url=canonical.url,
        canonical_url=canonical.url,
        url_hash=canonical.url_hash,
        host=canonical.host,
    )
    db_session.add(run)
    db_session.add(url)
    db_session.flush()

    storage = LocalFilesystemBackend(tmp_path)
    markdown = "# Dataset release\n\n" + ("Dataset methods and source notes. " * 40)
    storage.put("filtered/page.md", markdown.encode("utf-8"), content_type="text/markdown")
    storage.put(
        "filtered/page.json",
        json.dumps(
            {
                "title": "Dataset release",
                "elements": [
                    {
                        "element_id": "web-0",
                        "element_type": "NarrativeText",
                        "text": "Dataset methods and source notes.",
                    }
                ],
            }
        ).encode("utf-8"),
        content_type="application/json",
    )
    fetch = WebCrawlFetch(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        run_id=run.id,
        url_id=url.id,
        requested_url=canonical.url,
        final_url=canonical.url,
        status="success",
        status_code=200,
        title="Dataset release",
        markdown_blob_key="filtered/page.md",
        structured_blob_key="filtered/page.json",
        quality_score=0.82,
    )
    db_session.add(fetch)
    db_session.flush()

    classification = WebCorpusClassification(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        fetch_id=fetch.id,
        url_id=url.id,
        classifier_key=profile_result.profile.classifier_key,
        classifier_version=profile_result.profile.classifier_version,
        vertical="research",
        action="store_raw_only",
        confidence=0.4,
        labels_json=["research"],
    )
    db_session.add(classification)
    db_session.commit()
    db_session.refresh(profile_result.profile)

    blocked_result = sync_corpus_documents(
        session=db_session,
        storage=storage,
        corpus_id=corpus.id,
        config=document_sync_config_from_profile(
            profile_result.profile,
            limit=10,
            run_id=run.id,
        ),
    )

    classification.action = "materialize_document"
    db_session.add(classification)
    db_session.commit()
    allowed_result = sync_corpus_documents(
        session=db_session,
        storage=storage,
        corpus_id=corpus.id,
        config=document_sync_config_from_profile(
            profile_result.profile,
            limit=10,
            run_id=run.id,
        ),
    )

    assert blocked_result.processed_count == 0
    assert blocked_result.materialized_count == 0
    assert allowed_result.processed_count == 1
    assert allowed_result.materialized_count == 1


def test_campaign_workflow_classifies_then_materializes_profile_documents(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Workflow corpus")
    profile_result = upsert_campaign_profile(
        session=db_session,
        corpus_id=corpus.id,
        payload={
            "name": "research-workflow",
            "vertical": "research",
            "focus_terms": ["dataset"],
            "thresholds": {
                "document_threshold": 0.2,
                "min_action_relevance": 0.05,
                "min_quality_score": 0.1,
            },
        },
    )
    canonical = canonicalize_url("https://example.test/dataset-methods")
    run = WebCrawlRun(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        max_pages=1,
    )
    url = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        url=canonical.url,
        canonical_url=canonical.url,
        url_hash=canonical.url_hash,
        host=canonical.host,
    )
    db_session.add(run)
    db_session.add(url)
    db_session.flush()

    storage = LocalFilesystemBackend(tmp_path)
    markdown = "# Dataset methods\n\n" + ("Dataset release methods and notes. " * 40)
    storage.put("workflow/page.md", markdown.encode("utf-8"), content_type="text/markdown")
    storage.put(
        "workflow/page.json",
        json.dumps(
            {
                "title": "Dataset methods",
                "elements": [
                    {
                        "element_id": "web-0",
                        "element_type": "NarrativeText",
                        "text": "Dataset release methods and notes.",
                    }
                ],
            }
        ).encode("utf-8"),
        content_type="application/json",
    )
    fetch = WebCrawlFetch(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=project.id,
        run_id=run.id,
        url_id=url.id,
        requested_url=canonical.url,
        final_url=canonical.url,
        status="success",
        status_code=200,
        title="Dataset methods",
        markdown_blob_key="workflow/page.md",
        structured_blob_key="workflow/page.json",
        quality_score=0.84,
    )
    db_session.add(fetch)
    db_session.commit()
    db_session.refresh(profile_result.profile)

    result = run_campaign_workflow(
        session=db_session,
        storage=storage,
        client=None,
        corpus_id=corpus.id,
        profile=profile_result.profile,
        config=CampaignWorkflowConfig(
            run_id=run.id,
            classify_limit=10,
            document_limit=10,
        ),
    )

    assert result.steps == ("classify", "document_sync")
    assert result.classification is not None
    assert result.classification.classified_count == 1
    assert result.document_sync is not None
    assert result.document_sync.materialized_count == 1

    report = build_web_corpus_report(
        session=db_session,
        corpus_id=corpus.id,
        profile=profile_result.profile,
    )
    assert report.totals["successful_fetches"] == 1
    assert report.classification_action_counts == {"materialize_document": 1}
    assert report.materialized_documents == 1
    assert report.fetched_host_count == 1
    assert report.top_host_successful_fetch_share == 1.0

    package = _package_metadata(
        db_session,
        corpus_id=corpus.id,
        profile_id=profile_result.profile.id,
        profile_name=None,
    )
    assert package["profile"]["name"] == "research-workflow"
    assert package["report"]["totals"]["materialized_assets"] == 1

    gate = evaluate_quality_gate(
        report,
        WebCorpusQualityGateConfig(
            min_successful_fetches=1,
            min_fetched_hosts=1,
            min_classifications=1,
            min_materialized_assets=1,
        ),
    )
    failing_gate = evaluate_quality_gate(
        report,
        WebCorpusQualityGateConfig(min_reviewed=1),
    )
    host_dominance_gate = evaluate_quality_gate(
        report,
        WebCorpusQualityGateConfig(max_top_host_successful_fetch_share=0.5),
    )
    assert gate.passed is True
    assert failing_gate.passed is False
    assert failing_gate.failures["reviewed"] == {"actual": 0, "required": 1}
    assert host_dominance_gate.passed is False
    assert host_dominance_gate.failures["top_host_successful_fetch_share"] == {
        "actual": 1.0,
        "required": 0.5,
    }
