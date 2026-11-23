"""Pluggable embedders.

* HashingEmbedder (default): stemmed unigram+bigram feature hashing with corpus IDF weights.
  Deterministic, offline, no model download - ideal for CI and demos.
* FastEmbedEmbedder: real semantic embeddings (`pip install fastembed`), selected with
  EMBEDDING_BACKEND=fastembed. Stateless, so it scales to large corpora.
"""

from __future__ import annotations

import os
from typing import Protocol

import numpy as np
from sklearn.feature_extraction.text import HashingVectorizer

from .text import tokens


class Embedder(Protocol):
    dim: int

    def fit(self, texts: list[str]) -> None: ...
    def embed(self, texts: list[str]) -> np.ndarray: ...


def _analyzer(text: str) -> list[str]:
    toks = tokens(text)
    return toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:], strict=False)]


class HashingEmbedder:
    def __init__(self, dim: int = 2048):
        self.dim = dim
        self._vec = HashingVectorizer(analyzer=_analyzer, n_features=dim,
                                      alternate_sign=False, norm=None)
        self._idf = np.ones(dim, dtype=np.float32)

    def fit(self, texts: list[str]) -> None:
        x = (self._vec.transform(texts).toarray() > 0)
        df = x.sum(axis=0)
        self._idf = (np.log((1 + len(texts)) / (1 + df)) + 1).astype(np.float32)

    def embed(self, texts: list[str]) -> np.ndarray:
        x = self._vec.transform(texts).toarray().astype(np.float32)
        x = np.log1p(x) * self._idf
        norms = np.linalg.norm(x, axis=1, keepdims=True)
        return x / np.clip(norms, 1e-9, None)


class FastEmbedEmbedder:
    def __init__(self, model: str = "BAAI/bge-small-en-v1.5"):
        from fastembed import TextEmbedding  # optional dependency

        self._model = TextEmbedding(model)
        self.dim = len(next(iter(self._model.embed(["probe"]))))

    def fit(self, texts: list[str]) -> None:  # stateless
        return None

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.array(list(self._model.embed(texts)), dtype=np.float32)


def get_embedder() -> Embedder:
    if os.getenv("EMBEDDING_BACKEND", "hashing").lower() == "fastembed":
        return FastEmbedEmbedder()
    return HashingEmbedder()
