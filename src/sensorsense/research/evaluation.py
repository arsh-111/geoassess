"""Evaluation harness + regression gate.

    python -m sensorsense.research.evaluation                  # print report
    python -m sensorsense.research.evaluation --check          # fail on regression (CI)
    python -m sensorsense.research.evaluation --update-baseline

Systems compared on the golden set:
  tfidf_baseline  - the original TF-IDF retriever (retrieval metrics only)
  dense_qdrant    - single-shot dense retrieval from Qdrant (retrieval metrics only)
  agentic_graph   - LangGraph workflow (retrieval + generation + abstention metrics)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..rag import KnowledgeBase
from . import metrics as m
from .graph import build_graph
from .graph import run as run_graph
from .store import VectorStore, build_store

ROOT = Path(__file__).resolve().parents[3]
EVAL_DIR = ROOT / "eval"
K = 3
GENERATION_METRICS = ("faithfulness", "answer_relevancy", "key_point_recall",
                      "abstention_accuracy")


def load_golden(path: Path | str | None = None) -> list[dict]:
    path = Path(path or EVAL_DIR / "golden.jsonl")
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _retrieval_scores(keys: list[str], expected: list[str]) -> dict:
    return {"context_precision": m.context_precision(keys, expected),
            "context_recall": m.context_recall(keys, expected),
            "hit_rate": m.hit_rate(keys, expected), "mrr": m.mrr(keys, expected)}


def _mean(rows: list[dict]) -> dict:
    if not rows:
        return {}
    return {k: round(sum(r[k] for r in rows) / len(rows), 4) for k in rows[0]}


def evaluate(golden: list[dict], store: VectorStore | None = None) -> dict:
    store = store or build_store()
    graph = build_graph(store)
    tfidf = KnowledgeBase()
    answerable = [g for g in golden if g["answerable"]]

    systems: dict[str, list[dict]] = {"tfidf_baseline": [], "dense_qdrant": [],
                                       "agentic_graph": []}
    per_question: list[dict] = []
    abstain_ok: list[float] = []

    for g in golden:
        res = run_graph(g["question"], graph)
        abstain_ok.append(float(res["abstained"] == (not g["answerable"])))
        row = {"id": g["id"], "question": g["question"], "abstained": res["abstained"],
               "rewrites": res["rewrites"], "answer": res["answer"]}
        if g["answerable"]:
            exp = g["expected"]
            base_keys = [m.chunk_key(d) for d in tfidf.search(g["question"], k=K)]
            dense_keys = [m.chunk_key(d) for d in store.search(g["question"], k=K)]
            graph_keys = [m.chunk_key(d) for d in res["contexts"]]
            systems["tfidf_baseline"].append(_retrieval_scores(base_keys, exp))
            systems["dense_qdrant"].append(_retrieval_scores(dense_keys, exp))
            gen = _retrieval_scores(graph_keys, exp)
            if res["abstained"]:
                gen.update(faithfulness=0.0, answer_relevancy=0.0, key_point_recall=0.0)
            else:
                ctx_text = [d["text"] for d in res["contexts"]]
                gen.update(
                    faithfulness=m.faithfulness(res["answer"], ctx_text),
                    answer_relevancy=m.answer_relevancy(g["question"], res["answer"],
                                                        store.embedder.embed),
                    key_point_recall=m.key_point_recall(res["answer"], g["key_points"]))
            systems["agentic_graph"].append(gen)
            rounded = {k: round(v, 3) for k, v in gen.items()}
            row.update(retrieved=graph_keys, expected=exp, **rounded)
        per_question.append(row)

    summary = {name: _mean(rows) for name, rows in systems.items()}
    summary["agentic_graph"]["abstention_accuracy"] = round(sum(abstain_ok) / len(abstain_ok), 4)
    return {"n_questions": len(golden), "n_answerable": len(answerable), "k": K,
            "summary": summary, "per_question": per_question}


def check_regression(current: dict, baseline: dict, tolerance: float = 0.02) -> list[str]:
    failures = []
    for metric, base in baseline.items():
        cur = current.get(metric)
        if cur is None or cur < base - tolerance:
            failures.append(f"{metric}: {cur} < baseline {base} (tolerance {tolerance})")
    return failures


def render_markdown(result: dict) -> str:
    cols = ["context_precision", "context_recall", "hit_rate", "mrr", *GENERATION_METRICS]
    lines = ["# RAG evaluation report", "",
             f"{result['n_questions']} golden questions ({result['n_answerable']} answerable), "
             f"retrieval cut-off k={result['k']}. Generation metrics apply to the agentic graph.",
             "", "| system | " + " | ".join(cols) + " |",
             "|---|" + "---|" * len(cols)]
    for name, scores in result["summary"].items():
        lines.append(f"| {name} | " + " | ".join(str(scores.get(c, "-")) for c in cols) + " |")
    misses = [q for q in result["per_question"]
              if q.get("hit_rate") == 0.0 or q.get("key_point_recall", 1) < 1
              or (q["abstained"] and "hit_rate" in q)]
    lines += ["", "## Questions needing attention", ""]
    lines += ([f"- `{q['id']}` {q['question']} (rewrites={q['rewrites']}, "
               f"key_point_recall={q.get('key_point_recall')})" for q in misses]
              or ["None - all answerable questions fully covered."])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--golden", default=str(EVAL_DIR / "golden.jsonl"))
    ap.add_argument("--baseline", default=str(EVAL_DIR / "baseline.json"))
    ap.add_argument("--report", default=str(EVAL_DIR / "report.md"))
    ap.add_argument("--tolerance", type=float, default=0.02)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args(argv)

    result = evaluate(load_golden(args.golden))
    Path(args.report).write_text(render_markdown(result))
    print(render_markdown(result))

    current = result["summary"]["agentic_graph"]
    if args.update_baseline:
        Path(args.baseline).write_text(json.dumps(current, indent=2) + "\n")
        print(f"Baseline written to {args.baseline}")
    if args.check:
        baseline = json.loads(Path(args.baseline).read_text())
        failures = check_regression(current, baseline, args.tolerance)
        if failures:
            print("REGRESSION DETECTED:\n  " + "\n  ".join(failures))
            return 1
        print("No regression vs baseline.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
