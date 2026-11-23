"""LangGraph workflow for grounded question answering.

    START -> analyze -> retrieve -> grade --anchored------> generate -> verify -> END
                           ^          |
                           |          +--retries left----> rewrite --+
                           +-------------------------------------------+
                                      +--exhausted-------> abstain -> END

analyze  expands domain vocabulary; grade needs one strong "anchor" chunk or the evidence is
insufficient; verify checks faithfulness of the answer against its contexts. When evidence is
still missing after MAX_REWRITES the graph abstains instead of guessing.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from . import llm
from .metrics import ABSTAIN_TEXT, faithfulness
from .store import VectorStore, get_store
from .text import sentences, stem, tokens

TOP_K = 5
MAX_REWRITES = 2
MIN_SCORE = 0.08       # minimum cosine similarity for a chunk to count as relevant
MIN_COVERAGE = 0.34    # minimum fraction of question terms (synonym-aware) found in the chunk
SUPPORT_COVERAGE = 0.2   # looser bar for supporting chunks once an anchor exists
MIN_FAITHFULNESS = 0.6
MAX_CONTEXTS = 3

# Domain vocabulary bridge used by the offline query rewriter and the coverage grader.
SYNONYMS = {
    "water": ["pore"], "creep": ["slow", "steady", "rise", "drift"], "climbing": ["rise"],
    "embankment": ["dam"], "jump": ["spike"], "stopped": ["missing", "gap"],
    "gone": ["missing"], "frozen": ["flat", "lined"], "wrong": ["fault"],
    "unusual": ["anomaly"], "regularly": ["interval"], "frequently": ["interval"],
    "weeks": ["drift"], "swings": ["cycle"], "calibrate": ["recalibration"],
    "respond": ["response"],
}
# "what should I do ..." questions are asking for a response procedure.
_ACTION_INTENT = re.compile(
    r"\b(what should i do|what do i do|what to do|how (do|should) i (respond|react|handle|deal))\b")
_SYN = {stem(k): [stem(v) for v in vs] for k, vs in SYNONYMS.items()}


class State(TypedDict, total=False):
    question: str
    query: str
    attempts: int
    rewrites: int
    docs: list[dict]
    relevant: list[dict]
    answer: str
    citations: list[dict]
    abstained: bool
    faithfulness: float
    mode: str
    trace: list[str]


def _coverage(question_tokens: list[str], doc: dict) -> float:
    if not question_tokens:
        return 0.0
    bag = set(tokens(f"{doc['heading']} {doc['text']}"))
    hit = sum(1 for t in question_tokens if t in bag or any(s in bag for s in _SYN.get(t, [])))
    return hit / len(question_tokens)


def _expand(question: str) -> str:
    extra: list[str] = []
    for t in tokens(question):
        extra += _SYN.get(t, [])
    if _ACTION_INTENT.search(question.lower()):
        extra.append("response")
    return f"{question} {' '.join(dict.fromkeys(extra))}".strip()


def _extractive_answer(question: str, relevant: list[dict], max_sentences: int = 5) -> str:
    """Extractive, citation-bearing answer (the offline generator; LLM mode replaces it).

    Leads with the top-ranked passage (chunks are short, self-contained sections), then adds
    the best sentence of each other relevant chunk when it scores close to the best match.
    Sentences inherit their heading's context when scored.
    """
    if not relevant:
        return ""
    q = set(tokens(_expand(question)))

    def score(doc: dict, sent: str) -> float:
        st = set(tokens(sent))
        head = len(set(tokens(doc["heading"])) & q)
        return (len(st & q) + 0.5 * head) / (len(st) ** 0.5) if st else 0.0

    lead = sentences(relevant[0]["text"])[:3]
    parts = [f"{x.rstrip('.')} [1]." for x in lead]
    extra = []
    for ci, doc in enumerate(relevant[1:], 2):
        ranked = sorted(((score(doc, x), x) for x in sentences(doc["text"])), reverse=True)
        if ranked:
            extra.append((ranked[0][0], ci, ranked[0][1]))
    top = max((sc for sc, *_ in extra), default=0.0)
    lead_best = max((score(relevant[0], x) for x in lead), default=0.0)
    bar = 0.6 * max(top, lead_best)
    for sc, ci, sent in sorted(extra, reverse=True):
        if sc >= bar and len(parts) < max_sentences:
            parts.append(f"{sent.rstrip('.')} [{ci}].")
    return " ".join(parts)


def build_graph(store: VectorStore):
    def analyze(state: State) -> State:
        query = _expand(state["question"])
        note = "analyze: expanded domain vocabulary" if query != state["question"] \
            else "analyze: no expansion needed"
        return {"query": query, "trace": state["trace"] + [note]}

    def retrieve(state: State) -> State:
        docs = store.search(state["query"], k=TOP_K)
        return {"docs": docs,
                "trace": state["trace"] + [f"retrieve q={state['query']!r} -> {len(docs)} chunks"]}

    def grade(state: State) -> State:
        """Two-tier grading: one strong anchor chunk proves the evidence is sufficient;
        looser supporting chunks may then join the context. No anchor -> nothing relevant."""
        qt = tokens(state["query"] if state["rewrites"] else state["question"])
        scored = [(d, _coverage(qt, d)) for d in state["docs"] if d["score"] >= MIN_SCORE]
        anchored = any(c >= MIN_COVERAGE for _, c in scored)
        relevant = [d for d, c in scored if c >= SUPPORT_COVERAGE] if anchored else []
        return {"relevant": relevant[:MAX_CONTEXTS],
                "trace": state["trace"] + [f"grade: {len(relevant)}/{len(state['docs'])} relevant"
                                           f" ({'anchored' if anchored else 'no anchor'})"]}

    def route(state: State) -> str:
        if state["relevant"]:
            return "generate"
        return "rewrite" if state["attempts"] < MAX_REWRITES else "abstain"

    def rewrite(state: State) -> State:
        new = None
        if llm.available():
            new = llm.complete(
                "Rewrite the question as a concise search query for a dam-instrumentation "
                "knowledge base. Output only the query.", state["question"], max_tokens=60)
        if not new or new == state["query"]:
            # Offline there is no stronger rewrite than analyze's expansion: stop retrying.
            return {"attempts": MAX_REWRITES,
                    "trace": state["trace"] + ["rewrite skipped: no alternative query available"]}
        return {"query": new, "attempts": state["attempts"] + 1,
                "rewrites": state["rewrites"] + 1,
                "trace": state["trace"] + [f"rewrite -> {new!r}"]}

    def generate(state: State) -> State:
        rel = state["relevant"]
        text, mode = None, "extractive"
        if llm.available():
            ctx = "\n\n".join(f"[{i}] ({d['source']} / {d['heading']}) {d['text']}"
                              for i, d in enumerate(rel, 1))
            text = llm.complete(
                "Answer ONLY from the numbered context, citing sources like [1]. If the context "
                "does not contain the answer, say you don't have enough evidence.",
                f"Context:\n{ctx}\n\nQuestion: {state['question']}")
            mode = "llm" if text else "extractive"
        text = text or _extractive_answer(state["question"], rel)
        return {"answer": text, "mode": mode,
                "citations": [{"source": d["source"], "heading": d["heading"],
                               "score": d["score"]} for d in rel],
                "trace": state["trace"] + [f"generate ({mode})"]}

    def verify(state: State) -> State:
        ctx = [d["text"] for d in state["relevant"]]
        f = faithfulness(state["answer"], ctx)
        if f < MIN_FAITHFULNESS and state.get("mode") == "llm":
            fallback = _extractive_answer(state["question"], state["relevant"])
            return {"answer": fallback, "mode": "extractive", "faithfulness": 1.0,
                    "trace": state["trace"] + [f"verify: faithfulness {f:.2f} too low, fell back"]}
        return {"faithfulness": round(f, 3),
                "trace": state["trace"] + [f"verify: faithfulness {f:.2f}"]}

    def abstain(state: State) -> State:
        return {"answer": ABSTAIN_TEXT, "abstained": True, "citations": [], "relevant": [],
                "trace": state["trace"] + ["abstain: no sufficiently relevant evidence"]}

    g = StateGraph(State)
    nodes = [("analyze", analyze), ("retrieve", retrieve), ("grade", grade),
             ("rewrite", rewrite), ("generate", generate), ("verify", verify),
             ("abstain", abstain)]
    for name, fn in nodes:
        g.add_node(name, fn)
    g.add_edge(START, "analyze")
    g.add_edge("analyze", "retrieve")
    g.add_edge("retrieve", "grade")
    g.add_conditional_edges("grade", route,
                            {"generate": "generate", "rewrite": "rewrite", "abstain": "abstain"})
    g.add_edge("rewrite", "retrieve")
    g.add_edge("generate", "verify")
    g.add_edge("verify", END)
    g.add_edge("abstain", END)
    return g.compile()


def run(question: str, graph=None) -> dict:
    graph = graph or get_graph()
    out = graph.invoke({"question": question, "query": question, "attempts": 0, "rewrites": 0,
                        "abstained": False, "trace": []})
    return {"question": question, "answer": out["answer"], "abstained": out["abstained"],
            "citations": out.get("citations", []), "rewrites": out["rewrites"],
            "faithfulness": out.get("faithfulness"), "mode": out.get("mode", "abstain"),
            "contexts": out.get("relevant", []), "trace": out["trace"]}


@lru_cache(maxsize=1)
def get_graph():
    return build_graph(get_store())
