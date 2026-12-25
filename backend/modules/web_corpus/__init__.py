"""Private web corpus crawl-lake services."""

from backend.modules.web_corpus.config import CrawlConfig, CrawlResult
from backend.modules.web_corpus.runner import run_crawl
from backend.modules.web_corpus.service import create_corpus, enqueue_seed_urls

__all__ = [
    "CrawlConfig",
    "CrawlResult",
    "create_corpus",
    "enqueue_seed_urls",
    "run_crawl",
]
