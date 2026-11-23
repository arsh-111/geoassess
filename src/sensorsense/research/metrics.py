"""RAGAS-style evaluation metrics, implemented deterministically (no LLM judge).

Retrieval:   context_precision (rank-weighted), context_recall, hit_rate, mrr
Generation:  faithfulness (answer sentences supported by retrieved context),
             answer_relevancy (question/answer embedding cosine),
             key_point_recall (answer-correctness proxy against reference key points)

These are lexical approximations of the RAGAS definitions, chosen so evaluation is
reproducible and free to run in CI. Swap in an LLM judge for nuance (see README).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np

from .text import sentences, tokens

ABSTAIN_TEXT = "I don't have enough evidence in the knowledge base to answer that."


def chunk_key(doc: dict) -> str:
    return f"{doc['source']}#{doc['heading']}"


def context_precision(retrieved: Sequence[str], expected: Sequence[str]) -> float:
    """Mean precision@i over the ranks i holding a relevant chunk (RAGAS-style)."""
    hits, total = 0, 0.0
    for i, key in enumerate(retrieved, 1):
        if key in expected:
            hits += 1
            total += hits / i
    return total / hits if hits else 0.0


def context_recall(retrieved: Sequence[str], expected: Sequence[str]) -> float:
    return len(set(retrieved) & set(expected)) / len(expected) if expected else 1.0


def hit_rate(retrieved: Sequence[str], expected: Sequence[str]) -> float:
    return float(any(k in expected for k in retrieved))


def mrr(retrieved: Sequence[str], expected: Sequence[str]) -> float:
    for i, key in enumerate(retrieved, 1):
        if key in expected:
            return 1.0 / i
    return 0.0


def faithfulness(answer: str, contexts: Sequence[str], support: float = 0.7) -> float:
    """Fraction of answer sentences whose content words are mostly found in one context."""
    ctx = [set(tokens(c)) for c in contexts]
    claims = [set(tokens(s)) for s in sentences(answer)]
    claims = [c for c in claims if c]
    if not claims:
        return 0.0
    ok = sum(any(len(c & cs) / len(c) >= support for cs in ctx) for c in claims)
    return ok / len(claims)


def answer_relevancy(question: str, answer: str, embed: Callable[[list[str]], np.ndarray]) -> float:
    q, a = embed([question, answer])
    return float(max(0.0, np.dot(q, a)))


def key_point_recall(answer: str, key_points: Sequence[str]) -> float:
    if not key_points:
        return 1.0
    have = set(tokens(answer))
    found = sum(1 for kp in key_points if set(tokens(kp)) <= have)
    return found / len(key_points)


def is_abstention(answer: str) -> bool:
    return answer.strip() == ABSTAIN_TEXT
