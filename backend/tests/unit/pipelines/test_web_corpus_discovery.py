from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.models.projects.projects import Project
from backend.models.web_corpus import WebCrawlFetch, WebCrawlLink, WebCrawlRun, WebCrawlUrl
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.discovery import LinkDiscovery
from backend.modules.web_corpus.extract import ExtractedLink, ExtractedPage
from backend.modules.web_corpus.quality import score_url_candidate
from backend.modules.web_corpus.service import create_corpus
from backend.modules.web_corpus.url import canonicalize_url

pytestmark = pytest.mark.unit


def test_link_discovery_respects_min_frontier_score(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Discovery threshold corpus")
    source_url = canonicalize_url("https://example.test/start")
    target_url = canonicalize_url("https://example.test/assets/photo.jpg")
    run = WebCrawlRun(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
    )
    source = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url=source_url.url,
        canonical_url=source_url.url,
        url_hash=source_url.url_hash,
        host=source_url.host,
        depth=0,
        priority=100,
        frontier_score=1.0,
        status="fetched",
    )
    db_session.add(run)
    db_session.add(source)
    db_session.flush()
    fetch = WebCrawlFetch(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        run_id=run.id,
        url_id=source.id,
        requested_url=source_url.url,
        final_url=source_url.url,
        final_url_hash=source_url.url_hash,
    )
    db_session.add(fetch)
    db_session.flush()

    discovered, enqueued = LinkDiscovery(
        session=db_session,
        config=CrawlConfig(min_frontier_score=0.5),
    ).persist_and_enqueue_links(
        corpus=corpus,
        source=source,
        fetch=fetch,
        base_url=source_url.url,
        extracted=ExtractedPage(
            title="Start",
            text="Start",
            links=(ExtractedLink(href=target_url.url, anchor_text="Photo"),),
        ),
    )

    target_frontier = db_session.scalars(
        select(WebCrawlUrl)
        .where(WebCrawlUrl.corpus_id == corpus.id)
        .where(WebCrawlUrl.url_hash == target_url.url_hash)
    ).first()
    target_link = db_session.scalars(
        select(WebCrawlLink)
        .where(WebCrawlLink.corpus_id == corpus.id)
        .where(WebCrawlLink.to_url_hash == target_url.url_hash)
    ).one()
    assert discovered == 1
    assert enqueued == 0
    assert target_frontier is None
    assert target_link.link_kind == "anchor"


def test_link_discovery_clamps_persisted_edge_text(
    db_session: Session,
    project: Project,
) -> None:
    corpus = create_corpus(db_session, project_id=project.id, name="Clamped edge corpus")
    source_url = canonicalize_url("https://example.test/start")
    target_url = canonicalize_url("https://example.test/target")
    run = WebCrawlRun(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
    )
    source = WebCrawlUrl(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        url=source_url.url,
        canonical_url=source_url.url,
        url_hash=source_url.url_hash,
        host=source_url.host,
        depth=0,
        priority=100,
        frontier_score=1.0,
        status="fetched",
    )
    db_session.add(run)
    db_session.add(source)
    db_session.flush()
    fetch = WebCrawlFetch(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        run_id=run.id,
        url_id=source.id,
        requested_url=source_url.url,
        final_url=source_url.url,
        final_url_hash=source_url.url_hash,
    )
    db_session.add(fetch)
    db_session.flush()

    discovered, _ = LinkDiscovery(
        session=db_session,
        config=CrawlConfig(max_depth=0),
    ).persist_and_enqueue_links(
        corpus=corpus,
        source=source,
        fetch=fetch,
        base_url=source_url.url,
        extracted=ExtractedPage(
            title="Start",
            text="Start",
            links=(
                ExtractedLink(
                    href=target_url.url,
                    anchor_text="a" * 600,
                    rel="r" * 300,
                ),
            ),
        ),
    )

    target_link = db_session.scalars(
        select(WebCrawlLink)
        .where(WebCrawlLink.corpus_id == corpus.id)
        .where(WebCrawlLink.to_url_hash == target_url.url_hash)
    ).one()
    assert discovered == 1
    assert target_link.anchor_text is not None
    assert len(target_link.anchor_text) == 512
    assert target_link.rel is not None
    assert len(target_link.rel) == 256


def test_social_action_urls_score_below_frontier_threshold() -> None:
    target = canonicalize_url(
        "https://www.facebook.com/sharer/sharer.php?u=https%3A%2F%2Fexample.test%2Fstory"
    )

    scored = score_url_candidate(
        source=None,
        target=target,
        link=ExtractedLink(href=target.url, anchor_text="Share on Facebook"),
        focus_terms=("athletics", "recruiting"),
    )

    assert scored.score == 0
    assert "social_action_url" in scored.reasons
    assert "low_value_query" in scored.reasons


def test_redirect_and_app_store_urls_score_below_frontier_threshold() -> None:
    affiliate = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://prf.hn/click/camref:abc/destination:https%3A%2F%2Fexample.test"
        ),
        link=ExtractedLink(href="https://prf.hn/click/camref:abc", anchor_text="Tickets"),
        focus_terms=("athletics", "tickets"),
    )
    app_store = score_url_candidate(
        source=None,
        target=canonicalize_url("https://apps.apple.com/us/developer/example/id123"),
        link=ExtractedLink(href="https://apps.apple.com/us/developer/example/id123"),
        focus_terms=("athletics",),
    )

    assert affiliate.score == 0
    assert "redirect_or_affiliate_url" in affiliate.reasons
    assert app_store.score < 0.5
    assert "app_store_utility_url" in app_store.reasons


def test_multi_word_focus_terms_do_not_match_one_generic_token() -> None:
    scored = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/global/markets/correctional-high-abuse"),
        link=ExtractedLink(href="https://example.test/global/markets/correctional-high-abuse"),
        focus_terms=("high school sports", "college sports"),
    )

    assert scored.signals["focus_matches"] == []
    assert scored.score < 0.35
    assert "focus_match" not in scored.reasons
    assert "no_focus_match" in scored.reasons


def test_weak_focus_terms_do_not_clear_frontier_threshold_alone() -> None:
    scored = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/about/meet-the-team"),
        link=ExtractedLink(href="https://example.test/about/meet-the-team"),
        focus_terms=("team", "coach", "high school sports"),
    )

    assert scored.signals["focus_matches"] == ["team"]
    assert scored.score < 0.35
    assert "weak_focus_match" in scored.reasons


def test_share_query_urls_score_below_frontier_threshold() -> None:
    scored = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/2026/05/01/recruiting-update/?share=facebook"
        ),
        link=ExtractedLink(href="https://example.test/2026/05/01/recruiting-update/"),
        focus_terms=("recruiting",),
    )

    assert scored.score < 0.35
    assert "share_redirect_url" in scored.reasons


def test_action_share_query_urls_score_below_frontier_threshold() -> None:
    scored = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/p/nil-lawsuit?action=share&utm_source=substack"
        ),
        link=ExtractedLink(href="https://example.test/p/nil-lawsuit"),
        focus_terms=("nil", "college sports"),
    )

    assert scored.score < 0.35
    assert "share_redirect_url" in scored.reasons


def test_media_proxy_urls_score_below_frontier_threshold() -> None:
    scored = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://s.yimg.com/ny/api/res/1.2/example/resizefill/1200/630/format/jpg"
        ),
        link=ExtractedLink(href="https://s.yimg.com/ny/api/res/1.2/example"),
        focus_terms=("high school sports", "college sports", "nil", "recruiting"),
    )

    assert scored.score < 0.35
    assert "media_proxy_url" in scored.reasons


def test_pro_sports_noise_scores_below_amateur_sports_frontier_threshold() -> None:
    scored = score_url_candidate(
        source=None,
        target=canonicalize_url("https://www.nba.com/stats/team/1610612738/schedule"),
        link=ExtractedLink(href="https://www.nba.com/stats/team/1610612738/schedule"),
        focus_terms=("high school sports", "college sports", "nil", "recruiting"),
    )

    assert scored.score < 0.35
    assert "pro_sports_noise" in scored.reasons


def test_amateur_sports_pages_keep_frontier_priority() -> None:
    college = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/college-sports/football/recruiting/transfer-portal"
        ),
        link=ExtractedLink(
            href="https://example.test/college-sports/football/recruiting/transfer-portal",
            anchor_text="College football recruiting transfer portal",
        ),
        focus_terms=("high school sports", "college sports", "nil", "recruiting"),
    )
    high_school = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/sports/high-school/football/stats"),
        link=ExtractedLink(
            href="https://example.test/sports/high-school/football/stats",
            anchor_text="High school football stats",
        ),
        focus_terms=("high school sports", "college sports", "nil", "recruiting"),
    )

    assert college.score >= 0.35
    assert "focus_match" in college.reasons
    assert high_school.score >= 0.35
    assert "focus_match" in high_school.reasons


def test_commerce_and_betting_urls_score_below_frontier_threshold() -> None:
    shop = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/shop/college-football-jersey"),
        link=ExtractedLink(href="https://example.test/shop/college-football-jersey"),
        focus_terms=("college sports",),
    )
    betting = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/college-football/odds/moneyline"),
        link=ExtractedLink(href="https://example.test/college-football/odds/moneyline"),
        focus_terms=("college sports",),
    )

    assert shop.score < 0.35
    assert "commerce_or_betting_url" in shop.reasons
    assert betting.score < 0.35
    assert "commerce_or_betting_url" in betting.reasons


def test_comment_print_and_pagination_variants_score_below_frontier_threshold() -> None:
    comments = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/nil-analysis?mode=comments"),
        link=ExtractedLink(href="https://example.test/nil-analysis?mode=comments"),
        focus_terms=("nil", "college sports"),
    )
    reply = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/nil-analysis?replytocom=91771"),
        link=ExtractedLink(href="https://example.test/nil-analysis?replytocom=91771"),
        focus_terms=("nil", "college sports"),
    )
    paginated = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/presidential-actions/save-college-sports?query-11-page=78"
        ),
        link=ExtractedLink(
            href="https://example.test/presidential-actions/save-college-sports?query-11-page=78"
        ),
        focus_terms=("college sports",),
    )
    printer = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/sports/report-duquesne-player-transfer-portal"
            "?printerfriendly=true"
        ),
        link=ExtractedLink(
            href=(
                "https://example.test/sports/report-duquesne-player-transfer-portal"
                "?printerfriendly=true"
            )
        ),
        focus_terms=("transfer portal",),
    )

    assert comments.score < 0.35
    assert "comment_or_print_url" in comments.reasons
    assert reply.score < 0.35
    assert "comment_or_print_url" in reply.reasons
    assert paginated.score < 0.35
    assert "low_value_query" in paginated.reasons
    assert printer.score < 0.35
    assert "low_value_query" in printer.reasons


def test_discussion_media_and_gallery_variants_score_below_frontier_threshold() -> None:
    substack_comment = score_url_candidate(
        source=None,
        target=canonicalize_url("https://example.test/p/nil-market-trends/comments"),
        link=ExtractedLink(href="https://example.test/p/nil-market-trends/comments"),
        focus_terms=("nil", "college sports"),
    )
    forum_page = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/forum/gopher-recruiting/committed-recruits/paged/81/"
        ),
        link=ExtractedLink(
            href="https://example.test/forum/gopher-recruiting/committed-recruits/paged/81/"
        ),
        focus_terms=("recruiting", "college sports"),
    )
    video_page = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/video/sports/the-portal/recruiting-transfer-news"
        ),
        link=ExtractedLink(
            href="https://example.test/video/sports/the-portal/recruiting-transfer-news"
        ),
        focus_terms=("recruiting", "transfer portal"),
    )
    gallery_page = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/picture-gallery/sports/high-school/championship-photos"
        ),
        link=ExtractedLink(
            href="https://example.test/picture-gallery/sports/high-school/championship-photos"
        ),
        focus_terms=("high school sports",),
    )

    assert substack_comment.score < 0.35
    assert "comment_or_print_url" in substack_comment.reasons
    assert forum_page.score < 0.35
    assert "discussion_or_media_url" in forum_page.reasons
    assert video_page.score < 0.35
    assert "discussion_or_media_url" in video_page.reasons
    assert gallery_page.score < 0.35
    assert "discussion_or_media_url" in gallery_page.reasons


def test_encoded_mailto_path_scores_below_frontier_threshold() -> None:
    scored = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/high-school-recruiting/%E2%80%9Cmailto:coach@example.test%E2%80%9D"
        ),
        link=ExtractedLink(
            href=(
                "https://example.test/high-school-recruiting/"
                "%E2%80%9Cmailto:coach@example.test%E2%80%9D"
            )
        ),
        focus_terms=("high school sports", "recruiting"),
    )

    assert scored.score < 0.35
    assert "low_value_path" in scored.reasons


def test_embedded_social_path_scores_below_frontier_threshold() -> None:
    scored = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://example.test/sports/mens-basketball/stats/boxscore/facebook.com/team"
        ),
        link=ExtractedLink(
            href="https://example.test/sports/mens-basketball/stats/boxscore/facebook.com/team"
        ),
        focus_terms=("basketball stats",),
    )

    assert scored.score < 0.35
    assert "embedded_social_path" in scored.reasons


def test_podcast_and_video_utility_hosts_score_below_frontier_threshold() -> None:
    podcast = score_url_candidate(
        source=None,
        target=canonicalize_url(
            "https://podcasts.apple.com/us/podcast/recruiting-show/id123?l=fr-FR"
        ),
        link=ExtractedLink(href="https://podcasts.apple.com/us/podcast/recruiting-show/id123"),
        focus_terms=("recruiting",),
    )
    youtube = score_url_candidate(
        source=None,
        target=canonicalize_url("https://www.youtube.com/watch?v=srBmckSoc9Q"),
        link=ExtractedLink(href="https://www.youtube.com/watch?v=srBmckSoc9Q"),
        focus_terms=("athletics",),
    )

    assert podcast.score < 0.35
    assert "media_or_app_utility_host" in podcast.reasons
    assert youtube.score < 0.35
    assert "media_or_app_utility_host" in youtube.reasons
