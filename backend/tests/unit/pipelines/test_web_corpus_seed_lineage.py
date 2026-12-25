from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlmodel import Session, select

from backend.models.projects.projects import Project
from backend.models.web_corpus import WebCorpusSeed, WebCrawlUrl
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.crawler import WebCrawler
from backend.modules.web_corpus.reporting import build_web_corpus_report
from backend.modules.web_corpus.seed_lineage import lineage_from_metadata
from backend.modules.web_corpus.service import create_corpus, enqueue_seed_urls

pytestmark = pytest.mark.unit


def test_structured_seed_metadata_is_persisted_on_seed_and_frontier(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Seed lineage corpus")

    seed_count, queued_count = enqueue_seed_urls(
        db_session,
        corpus=corpus,
        seed_urls=[
            {
                "url": "https://example.test/staff",
                "seed_group": "duke-mbb-staff",
                "subject_name": "Jonas Selwyn",
                "subject_kind": "coach",
                "organization": "Duke",
            }
        ],
    )

    assert (seed_count, queued_count) == (1, 1)
    seed = db_session.scalars(select(WebCorpusSeed)).one()
    assert seed.metadata_json["seed_group"] == "duke-mbb-staff"
    assert seed.metadata_json["subject_name"] == "Jonas Selwyn"

    frontier = db_session.scalars(select(WebCrawlUrl)).one()
    lineage = lineage_from_metadata(frontier.metadata_json)
    assert lineage["seed_ids"] == [str(seed.id)]
    assert lineage["seed_groups"] == ["duke-mbb-staff"]
    assert lineage["seed_subjects"] == [
        {
            "name": "Jonas Selwyn",
            "kind": "coach",
            "organization": "Duke",
        }
    ]

    seed_count, queued_count = enqueue_seed_urls(
        db_session,
        corpus=corpus,
        seed_urls=[
            {
                "url": "https://example.test/staff",
                "seed_group": "acc-coaches",
                "subject_name": "Jonas Selwyn",
            }
        ],
    )
    assert (seed_count, queued_count) == (1, 0)
    db_session.refresh(seed)
    db_session.refresh(frontier)
    assert seed.metadata_json["seed_groups"] == ["duke-mbb-staff", "acc-coaches"]
    assert lineage_from_metadata(frontier.metadata_json)["seed_groups"] == [
        "duke-mbb-staff",
        "acc-coaches",
    ]


def test_discovered_frontier_records_seed_group_intersections(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Seed intersection corpus")
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "alpha.test":
            return _html_response('<a href="https://shared.test/profile">Shared profile</a>')
        if request.url.host == "beta.test":
            return _html_response('<a href="https://shared.test/profile">Shared profile</a>')
        return _html_response("<h1>Shared athlete profile</h1>")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = WebCrawler(
            session=db_session,
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(
                max_pages=2,
                max_depth=1,
                same_host_only=False,
                enforce_public_network_targets=False,
                respect_robots=False,
            ),
        ).run(
            corpus_id=corpus.id,
            seed_urls=[
                {
                    "url": "https://alpha.test/",
                    "seed_group": "staff-alpha",
                    "subject_name": "Coach Alpha",
                },
                {
                    "url": "https://beta.test/",
                    "seed_group": "staff-beta",
                    "subject_name": "Coach Beta",
                },
            ],
        )

    assert result.fetched_count == 2
    shared = db_session.scalars(
        select(WebCrawlUrl).where(WebCrawlUrl.canonical_url == "https://shared.test/profile")
    ).one()
    shared_lineage = lineage_from_metadata(shared.metadata_json)
    assert shared_lineage["seed_groups"] == ["staff-alpha", "staff-beta"]
    assert len(shared_lineage["source_url_ids"]) == 2
    assert len(shared_lineage["source_fetch_ids"]) == 2

    report = build_web_corpus_report(session=db_session, corpus_id=corpus.id).as_dict()
    summary = report["seed_lineage_summary"]
    groups = {row["seed_group"]: row for row in summary["top_seed_groups"]}
    assert groups["staff-alpha"]["frontier_urls"] == 2
    assert groups["staff-beta"]["frontier_urls"] == 2
    assert summary["top_seed_group_intersections"] == [
        {"seed_groups": ["staff-alpha", "staff-beta"], "frontier_urls": 1}
    ]


def _html_response(body: str) -> httpx.Response:
    return httpx.Response(
        200,
        headers={"content-type": "text/html; charset=utf-8"},
        text=f"<html><head><title>Seed page</title></head><body>{body}</body></html>",
    )
