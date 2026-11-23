"""Question-answering agent.

Two modes, same tools:
  * LLM mode  - if ANTHROPIC_API_KEY is set and `anthropic` is installed, the model plans
                and calls tools in a bounded loop.
  * Offline   - deterministic intent router so the project works with no API key (and is
                fully testable in CI).
"""

from __future__ import annotations

import json
import os
import re

from . import data
from .tools import TOOL_SPECS, run_tool

MAX_STEPS = 8
MODEL = os.getenv("SENSORSENSE_MODEL", "claude-sonnet-4-6")
SYSTEM = (
    "You are SensorSense, an assistant for dam safety monitoring. Use the tools to ground "
    "every claim in data or the runbooks; never invent readings. For an abnormal instrument, "
    "run root_cause_analysis and explain the evidence. Distinguish structural causes from "
    "instrument and telemetry faults. Be concise and state uncertainty. You advise engineers; "
    "you do not make safety-critical decisions."
)

SENSOR_ID = re.compile(r"\b[A-Za-z]{2}-\d{2}\b")

# Offline intent routing: the first matching intent wins, checked in this order.
INTENTS: list[tuple[str, tuple[str, ...]]] = [
    ("rca", ("root cause", "why is", "why does", "what caused", "cause of", "diagnos",
             "explain the alert", "rca")),
    ("lag", ("lag", "delay", "how long", "how quickly", "how fast", "respond to", "response time")),
    ("hysteresis", ("hysteresis", "loop", "stiffness", "damping", "backbone")),
    ("changepoint", ("changepoint", "change point", "when did", "since when", "onset")),
    ("forecast", ("forecast", "predict", "next", "expect", "tomorrow", "confidence interval")),
    ("quality", ("data quality", "stuck", "spike", "faulty", "broken", "gap")),
]
FLEET_WORDS = ("all sensors", "overview", "fleet", "which sensors", "any alert", "status of",
               "dam status", "everything")
KNOWLEDGE_WORDS = ("how", "why", "what", "runbook", "should", "threshold", "mean", "cause")
DRIVER_WORDS = {"rainfall": ("rain", "storm"), "reservoir": ("reservoir", "water level", "pool"),
                "temperature": ("temperature", "thermal", "heat", "cold")}


def _llm_available() -> bool:
    if not os.getenv("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def _llm_answer(question: str) -> dict:
    import anthropic

    client = anthropic.Anthropic()
    tools = [{"name": n, "description": s["description"], "input_schema": s["schema"]}
             for n, s in TOOL_SPECS.items()]
    messages: list[dict] = [{"role": "user", "content": question}]
    calls: list[dict] = []
    for _ in range(MAX_STEPS):
        resp = client.messages.create(model=MODEL, max_tokens=1500, system=SYSTEM,
                                      tools=tools, messages=messages)
        if resp.stop_reason != "tool_use":
            text = "".join(b.text for b in resp.content if b.type == "text")
            return {"mode": "llm", "answer": text, "tool_calls": calls}
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in resp.content:
            if block.type == "tool_use":
                out = run_tool(block.name, dict(block.input))
                calls.append({"tool": block.name, "args": dict(block.input)})
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": json.dumps(out, default=str)[:8000]})
        messages.append({"role": "user", "content": results})
    return {"mode": "llm", "answer": "Stopped: tool-call limit reached.", "tool_calls": calls}


# --------------------------------------------------------------------------- offline router
def _intent(ql: str) -> str:
    for name, words in INTENTS:
        if any(w in ql for w in words):
            return name
    return "health"


def _driver(ql: str) -> str | None:
    for driver, words in DRIVER_WORDS.items():
        if any(w in ql for w in words):
            return driver
    return None


def _describe(sid: str, intent: str, ql: str, call) -> str:
    """One sentence per sensor for the chosen intent."""
    unit = data.spec(sid).unit
    if intent == "rca":
        r = call("root_cause_analysis", sensor_id=sid)
        if "error" in r:
            return f"{sid}: {r['error']}"
        evidence = " ".join(f"({i + 1}) {e}" for i, e in
                            enumerate(r["hypotheses"][0]["evidence_for"][:3]))
        return f"{r['summary']} Evidence: {evidence}"
    if intent == "lag":
        drivers = [_driver(ql)] if _driver(ql) else data.drivers_of(sid)
        parts = []
        for d in drivers:
            r = call("analyze_lag", sensor_id=sid, driver=d)
            if "error" in r:
                parts.append(f"{d}: {r['error']}")
            elif r["accepted"]:
                parts.append(f"lags {d} by about {r['lag_hours']:.0f} h "
                             f"({r['agreement']} methods agree)")
            else:
                parts.append(f"{d} lag inconclusive (methods disagree, {r['agreement']})")
        return f"{sid}: " + "; ".join(parts) + "."
    if intent == "hysteresis":
        load = "temperature" if _driver(ql) == "temperature" else "reservoir"
        r = call("analyze_hysteresis", sensor_id=sid, load=load)
        m = r.get("metrics") or {}
        if not m:
            return f"{sid}: {r.get('note', r.get('error', 'no hysteresis result'))}"
        return (f"{sid} vs {load}: {m['n_cycles']:.0f} cycles, normalised loop area "
                f"{m['normalized_loop_area']}, equivalent damping {m['equivalent_damping_ratio']}"
                f", secant stiffness {m['secant_stiffness']} {unit} per unit load, residual per "
                f"cycle {m['residual_per_cycle_mean']} {unit}.")
    if intent == "changepoint":
        r = call("detect_changepoints", sensor_id=sid, on="residual")
        cps = r.get("changepoints", [])
        return (f"{sid}: behaviour changed (beyond what the loads explain) on "
                f"{', '.join(c[:10] for c in cps)}." if cps else
                f"{sid}: no changepoint beyond what the loads explain.")
    if intent == "forecast":
        r = call("forecast", sensor_id=sid, horizon_hours=72)
        if "error" in r:
            return f"{sid}: {r['error']}"
        last = r["points"][-1]
        return (f"{sid}: in 72 h about {last['yhat']} {unit} (90% conformal interval "
                f"{last['lower']} to {last['upper']}).")
    if intent == "quality":
        r = call("check_data_quality", sensor_id=sid)
        return f"{sid}: data-quality issues: {', '.join(r['issues']) or 'none'}."
    h = call("health_check", sensor_id=sid)
    return f"{sid}: {h['status']} - {'; '.join(h['reasons']) or 'behaving as the loads predict'}."


def _offline_answer(question: str) -> dict:
    ql = question.lower()
    ids = [i.upper() for i in SENSOR_ID.findall(question)]
    ids = [i for i in dict.fromkeys(ids) if i in data.SENSORS]
    calls: list[dict] = []
    lines: list[str] = []

    def call(name: str, **args) -> dict:
        calls.append({"tool": name, "args": args})
        return run_tool(name, args)

    intent = _intent(ql)
    if not ids and any(w in ql for w in FLEET_WORDS):
        fleet = call("fleet_status")
        flagged = [s for s in fleet["sensors"] if s["status"] != "OK"]
        lines.append(f"Fleet: {fleet['counts']['ALERT']} ALERT, {fleet['counts']['WATCH']} "
                     f"WATCH, {fleet['counts']['OK']} OK.")
        lines += [f"{s['sensor_id']}: {s['status']} - {'; '.join(s['reasons'])}."
                  for s in flagged]
    for sid in ids:
        lines.append(_describe(sid, intent, ql, call))

    sources: list[dict] = []
    needs_kb = not ids and not lines or (any(w in ql for w in KNOWLEDGE_WORDS)
                                         and intent in ("health", "quality"))
    if needs_kb:
        # Sensor IDs mean nothing to the runbooks; translate them to the instrument type.
        kb_question = SENSOR_ID.sub(
            lambda mo: data.SENSORS[mo.group(0).upper()].kind.replace("_", " ")
            if mo.group(0).upper() in data.SENSORS else "", question)
        res = call("research", question=kb_question)
        sources = [{"source": c["source"], "heading": c["heading"], "score": c["score"]}
                   for c in res.get("citations", [])]
        if res.get("answer"):
            lines.append(f"Guidance: {res['answer']}")
    if not lines:
        lines.append("I couldn't find relevant data or guidance. Try naming an instrument, "
                     "e.g. PZ-03.")
    return {"mode": "offline", "answer": "\n".join(lines), "tool_calls": calls,
            "sources": sources}


def answer(question: str) -> dict:
    if _llm_available():
        try:
            return _llm_answer(question)
        except Exception as exc:  # network/API failure -> degrade gracefully
            result = _offline_answer(question)
            result["note"] = f"LLM unavailable ({type(exc).__name__}); used offline router."
            return result
    return _offline_answer(question)
