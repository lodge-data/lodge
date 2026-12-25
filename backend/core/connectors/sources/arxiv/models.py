"""Data contracts for arXiv connector records."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ArxivPaper:
    arxiv_id: str
    title: str
    summary: str
    authors: tuple[str, ...]
    categories: tuple[str, ...]
    published: datetime
    updated: datetime
    pdf_url: str
    source_url: str
    estimated_size: int

    @property
    def safe_id(self) -> str:
        return re.sub(r"[^A-Za-z0-9._-]+", "_", self.arxiv_id).strip("_")

    @property
    def path(self) -> str:
        return f"arxiv:{self.safe_id}.pdf"

    @property
    def filename(self) -> str:
        title = re.sub(r"\s+", " ", self.title).strip()
        title = re.sub(r"[^A-Za-z0-9 ._()-]+", "", title)[:96].strip()
        return f"{self.safe_id} - {title or self.safe_id}.pdf"
