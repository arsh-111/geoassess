"""Retrieval and answer-quality metrics (pure functions)."""


import pytest

from sensorsense.research import metrics as M


def test_context_precision_is_rank_weighted():
    # relevant at ranks 1 and 3 -> (1/1 + 2/3) / 2
    assert M.context_precision(["a", "x", "c"], ["a", "c"]) == pytest.approx(5 / 6)
    assert M.context_precision(["x", "y"], ["a"]) == 0.0


def test_recall_hit_rate_mrr():
    assert M.context_recall(["a", "x"], ["a", "b"]) == 0.5
    assert M.hit_rate(["x", "a"], ["a"]) == 1.0
    assert M.mrr(["x", "y", "a"], ["a"]) == pytest.approx(1 / 3)
    assert M.mrr(["x"], ["a"]) == 0.0


def test_faithfulness_detects_unsupported_claims():
    ctx = ["A steady rise in pore pressure can indicate blocked drains or internal erosion."]
    good = "Blocked drains or internal erosion can cause a steady rise in pore pressure [1]."
    bad = "The dam was constructed in 1962 using Roman concrete [1]."
    assert M.faithfulness(good, ctx) == 1.0
    assert M.faithfulness(bad, ctx) == 0.0
    assert M.faithfulness(f"{good} {bad}", ctx) == 0.5


def test_key_point_recall():
    ans = "Notify the responsible engineer and take a manual verification reading."
    assert M.key_point_recall(ans, ["responsible engineer", "manual verification"]) == 1.0
    assert M.key_point_recall(ans, ["responsible engineer", "evacuate downstream"]) == 0.5
