"""Qdrant-backed vector store.

Backends (first match wins):  QDRANT_URL (server/cloud) -> QDRANT_PATH (on-disk local)
-> in-memory. The collection is rebuilt from the markdown knowledge base at startup, which
keeps the index consistent with the (small) corpus and with the embedder's fitted state.
"""

from __future__ import annotations

import os
import uuid
from functools import lru_cache

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from .embeddings import Embedder, get_embedder
from .ingest import load_chunks

COLLECTION = "sensorsense_kb"


def make_client() -> QdrantClient:
    if os.getenv("QDRANT_URL"):
        return QdrantClient(url=os.environ["QDRANT_URL"], api_key=os.getenv("QDRANT_API_KEY"))
    if os.getenv("QDRANT_PATH"):
        return QdrantClient(path=os.environ["QDRANT_PATH"])
    return QdrantClient(":memory:")


class VectorStore:
    def __init__(self, embedder: Embedder, client: QdrantClient | None = None,
                 collection: str = COLLECTION):
        self.embedder = embedder
        self.client = client or make_client()
        self.collection = collection
        self.size = 0

    def index(self, chunks: list[dict]) -> None:
        # headings are the strongest topical signal in runbooks, so weight them x2
        texts = [f"{c['heading']}. {c['heading']}. {c['text']}" for c in chunks]
        self.embedder.fit(texts)
        vectors = self.embedder.embed(texts)
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self.client.create_collection(
            self.collection,
            vectors_config=VectorParams(size=int(vectors.shape[1]), distance=Distance.COSINE),
        )
        points = [
            PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{c['source']}#{c['heading']}")),
                        vector=vectors[i].tolist(), payload=c)
            for i, c in enumerate(chunks)
        ]
        self.client.upsert(self.collection, points=points)
        self.size = len(points)

    def search(self, query: str, k: int = 5) -> list[dict]:
        vec = self.embedder.embed([query])[0].tolist()
        res = self.client.query_points(self.collection, query=vec, limit=k, with_payload=True)
        return [{**(p.payload or {}), "score": round(float(p.score), 4)} for p in res.points]


def build_store(directory=None, embedder: Embedder | None = None) -> VectorStore:
    store = VectorStore(embedder or get_embedder())
    store.index(load_chunks(directory))
    return store


@lru_cache(maxsize=1)
def get_store() -> VectorStore:
    return build_store()
