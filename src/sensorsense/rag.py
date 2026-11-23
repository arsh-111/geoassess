"""Lightweight RAG retriever over the markdown knowledge base (TF-IDF + cosine)."""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "knowledge"


def chunk_markdown(text: str, source: str) -> list[dict]:
    chunks, heading, buf = [], "", []

    def flush() -> None:
        body = " ".join(buf).strip()
        if body:
            chunks.append({"source": source, "heading": heading, "text": body})

    for line in text.splitlines():
        if line.startswith("#"):
            flush()
            buf.clear()
            heading = line.lstrip("# ").strip()
        elif line.strip():
            buf.append(line.strip())
    flush()
    return chunks


class KnowledgeBase:
    def __init__(self, directory: Path | str | None = None):
        directory = Path(directory or os.getenv("KNOWLEDGE_DIR") or DEFAULT_DIR)
        self.chunks: list[dict] = []
        for path in sorted(directory.glob("*.md")):
            self.chunks += chunk_markdown(path.read_text(encoding="utf-8"), path.name)
        if not self.chunks:
            raise ValueError(f"No knowledge documents found in {directory}")
        self.vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2),
                                          sublinear_tf=True)
        corpus = [f"{c['heading']} {c['text']}" for c in self.chunks]
        self.matrix = self.vectorizer.fit_transform(corpus)

    def search(self, query: str, k: int = 3, min_score: float = 0.05) -> list[dict]:
        scores = cosine_similarity(self.vectorizer.transform([query]), self.matrix)[0]
        order = scores.argsort()[::-1][:k]
        return [
            {**self.chunks[i], "score": round(float(scores[i]), 3)}
            for i in order if scores[i] >= min_score
        ]


@lru_cache(maxsize=1)
def get_kb() -> KnowledgeBase:
    return KnowledgeBase()


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()
