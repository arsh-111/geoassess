"""Tests for the agentic RAG stack: metrics, vector store, LangGraph paths, regression gate."""

import json

import pytest

from sensorsense import tools
from sensorsense.research import graph as G
from sensorsense.research import llm
from sensorsense.research import metrics as M
from sensorsense.research.evaluation import (
    EVAL_DIR,
    check_regression,
    evaluate,
    load_golden,
)
from sensorsense.research.store import build_store


@pytest.fixture(scope="module")
def store():
    return build_store()


@pytest.fixture(scope="module")
def graph(store):
    return G.build_graph(store)


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


# ---------- metrics: hand-computed expectations ----------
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


# ---------- vector store ----------
def test_store_indexes_and_retrieves_semantically(store):
    assert store.size >= 20
    top = store.search("blocked drains internal erosion pore pressure rising", k=3)
    assert top[0]["heading"] == "Slow upward drift"
    assert all(0 <= d["score"] <= 1.0001 for d in top)


# ---------- LangGraph behaviour ----------
def test_grounded_answer_has_citations(graph):
    out = G.run("How often should instruments be recalibrated?", graph)
    assert not out["abstained"]
    assert out["citations"][0]["heading"] == "Recalibration intervals"
    assert "[1]" in out["answer"] and out["faithfulness"] == 1.0
    assert out["trace"][0].startswith("analyze") and any("generate" in t for t in out["trace"])


def test_vocabulary_bridge_resolves_colloquial_question(graph):
    out = G.run("The water pressure in the embankment keeps creeping upward week after week.",
                graph)
    assert out["citations"][0]["heading"] == "Slow upward drift"
    assert "blocked drains" in out["answer"].lower()


@pytest.mark.parametrize("q", ["What is the best pizza topping?", "Who won the cricket world cup?",
                               "How do I configure a Kubernetes ingress controller?"])
def test_abstains_when_out_of_domain(graph, q):
    out = G.run(q, graph)
    assert out["abstained"] and out["answer"] == M.ABSTAIN_TEXT
    assert out["citations"] == [] and "abstain" in out["trace"][-1]


@pytest.mark.xfail(strict=True, reason="Known limitation: lexical grader cannot detect an "
                   "on-topic but unanswerable question. Needs an LLM/NLI grader.")
def test_near_miss_unanswerable_should_abstain(graph):
    assert G.run("What is the recommended pore pressure limit for our dam?", graph)["abstained"]


def _fake_llm(monkeypatch, generated: str):
    monkeypatch.setattr(llm, "available", lambda: True)

    def complete(system, prompt, max_tokens=600):
        if system.startswith("Rewrite"):
            return "piezometer slow upward drift pore pressure blocked drains"
        return generated

    monkeypatch.setattr(llm, "complete", complete)


def test_llm_rewrite_loop_recovers_from_failed_retrieval(graph, monkeypatch):
    _fake_llm(monkeypatch, "Blocked drains, internal erosion, or reduced seepage-path "
                           "capacity can indicate a steady rise in pore pressure [1].")
    out = G.run("zzqq flurb gizmo", graph)
    assert out["rewrites"] == 1 and not out["abstained"]
    assert out["mode"] == "llm" and out["citations"][0]["heading"] == "Slow upward drift"
    assert any(t.startswith("rewrite") for t in out["trace"])


def test_verify_node_rejects_hallucinated_llm_answer(graph, monkeypatch):
    _fake_llm(monkeypatch, "The dam was constructed in 1962 using Roman concrete [1].")
    out = G.run("How often should instruments be recalibrated?", graph)
    assert out["mode"] == "extractive"            # fell back to grounded extractive answer
    assert "1962" not in out["answer"] and "verify: faithfulness" in " ".join(out["trace"])


def test_retries_are_bounded(graph, monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    n = {"rewrites": 0}

    def complete(system, prompt, max_tokens=600):
        n["rewrites"] += 1
        return f"nonsense query {n['rewrites']}"

    monkeypatch.setattr(llm, "complete", complete)
    out = G.run("zzqq flurb gizmo", graph)
    assert out["abstained"] and out["rewrites"] == G.MAX_REWRITES


# ---------- tool / API integration ----------
def test_research_tool_validates_input():
    assert "error" in tools.run_tool("research", {"question": ""})
    res = tools.run_tool("research", {"question": "When should a sensor be replaced?"})
    assert res["citations"][0]["heading"] == "Replacement" and "contexts" not in res


# ---------- evaluation regression gate ----------
@pytest.fixture(scope="module")
def dev_result(store):
    return evaluate(load_golden(), store)


def test_quality_floors(dev_result):
    s = dev_result["summary"]["agentic_graph"]
    assert s["hit_rate"] >= 0.95 and s["context_recall"] >= 0.9
    assert s["context_precision"] >= 0.85 and s["faithfulness"] >= 0.95
    assert s["key_point_recall"] >= 0.8 and s["abstention_accuracy"] == 1.0


def test_agentic_retrieval_beats_baselines(dev_result):
    sm = dev_result["summary"]
    for metric in ("context_precision", "context_recall", "mrr"):
        assert sm["agentic_graph"][metric] >= sm["tfidf_baseline"][metric]
        assert sm["agentic_graph"][metric] >= sm["dense_qdrant"][metric]


def test_no_regression_vs_committed_baseline(dev_result):
    baseline = json.loads((EVAL_DIR / "baseline.json").read_text())
    assert check_regression(dev_result["summary"]["agentic_graph"], baseline) == []


def test_regression_gate_catches_degradation():
    base = {"hit_rate": 1.0, "faithfulness": 1.0}
    assert check_regression({"hit_rate": 0.99, "faithfulness": 1.0}, base) == []
    fails = check_regression({"hit_rate": 0.8, "faithfulness": 1.0}, base)
    assert len(fails) == 1 and "hit_rate" in fails[0]
    assert check_regression({"faithfulness": 1.0}, base)  # missing metric counts as failure


def test_heldout_set_abstains_on_unrelated_questions(store):
    held = [g for g in load_golden(EVAL_DIR / "heldout.jsonl") if g["id"] in ("h02", "h07")]
    res = evaluate(held, store)
    assert res["summary"]["agentic_graph"]["abstention_accuracy"] == 1.0
