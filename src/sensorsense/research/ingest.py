"""Load and chunk the markdown knowledge base (one chunk per heading section)."""

from __future__ import annotations

import os
from pathlib import Path

from ..rag import DEFAULT_DIR, chunk_markdown


def load_chunks(directory: Path | str | None = None) -> list[dict]:
    directory = Path(directory or os.getenv("KNOWLEDGE_DIR") or DEFAULT_DIR)
    chunks: list[dict] = []
    for path in sorted(directory.glob("*.md")):
        chunks += chunk_markdown(path.read_text(encoding="utf-8"), path.name)
    # drop title-only chunks that merely repeat the document intro
    chunks = [c for c in chunks if c["heading"]]
    if not chunks:
        raise ValueError(f"No knowledge documents found in {directory}")
    return chunks
