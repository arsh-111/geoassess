"""Question-answering agent, scoped to one asset.

Two modes, same tools:
  * LLM mode  - the model plans and calls tools in a bounded loop (the asset in view is
                filled in for it). Groq when GROQ_API_KEY is set (OpenAI-compatible tool
                calling over httpx), else Claude when ANTHROPIC_API_KEY is set and
                `anthropic` is installed.
  * Offline   - deterministic intent router so the project works with no API key (and is
                fully testable in CI).

``on_event`` (optional) receives ``{"type": "tool_start" | "tool_end", "tool", "args"}`` as
each tool runs, so a client can show progress and focus the instrument being analysed.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable

from .tools import TOOL_SPECS, run_tool

OnEvent = Callable[[dict], None] | None

MAX_STEPS = 8
MODEL = os.getenv("SENSORSENSE_MODEL", "claude-sonnet-4-6")
GROQ_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1") + "/chat/completions"
SYSTEM = (
    "You are SensorSense, an assistant for geotechnical monitoring of dams, mines, lakes, "
    "metro stations and airports. Use the tools to ground every claim in data or the "
    "runbooks; never invent readings. For an abnormal instrument, run root_cause_analysis and "
    "explain the evidence. Distinguish structural causes from instrument and telemetry "
    "faults. Be concise and state uncertainty. You advise engineers; you do not make "
    "safety-critical decisions."
)

SENSOR_ID = re.compile(r"\b[A-Za-z]{2,3}-\d{2,3}\b")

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
FLEET_WORDS = ("all sensors", "all instruments", "overview", "fleet", "which sensors",
               "any alert", "status of", "dam status", "asset status", "site status",
               "everything")
KNOWLEDGE_WORDS = ("how", "why", "what", "runbook", "should", "threshold", "mean", "cause")
DRIVER_WORDS = {"rainfall": ("rain", "storm"),
                "water_level": ("reservoir", "water level", "pool", "groundwater", "lake level"),
                "temperature": ("temperature", "thermal", "heat", "cold"),
                "excavation": ("excavation", "excavat", "digging", "blast"),
                "traffic": ("traffic", "aircraft", "train", "movements")}


def _groq_model() -> str:
    return os.getenv("SENSORSENSE_GROQ_MODEL", "llama-3.3-70b-versatile")


def _system(asset_id: str | None) -> str:
    return SYSTEM + (f" The user is looking at asset '{asset_id}'; use it as asset_id."
                     if asset_id else "")


def _run(name: str, args: dict, asset_id: str | None, calls: list, on_event: OnEvent) -> dict:
    """Run one tool for the LLM loop: fill in the asset in view, record and report it."""
    props = TOOL_SPECS.get(name, {}).get("schema", {}).get("properties", {})
    if asset_id and "asset_id" in props and not args.get("asset_id"):
        args["asset_id"] = asset_id
    calls.append({"tool": name, "args": args})
    if on_event:
        on_event({"type": "tool_start", "tool": name, "args": args})
    out = run_tool(name, args)
    if on_event:
        on_event({"type": "tool_end", "tool": name, "args": args, "ok": "error" not in out})
    return out


def _groq_answer(question: str, asset_id: str | None, on_event: OnEvent = None,
                 client=None) -> dict:
    import httpx

    model = _groq_model()
    tools = [{"type": "function", "function": {"name": n, "description": s["description"],
                                               "parameters": s["schema"]}}
             for n, s in TOOL_SPECS.items()]
    messages: list[dict] = [{"role": "system", "content": _system(asset_id)},
                            {"role": "user", "content": question}]
    calls: list[dict] = []
    http = client or httpx.Client(timeout=60)
    headers = {"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"}
    try:
        for _ in range(MAX_STEPS):
            resp = http.post(GROQ_URL, headers=headers, json={
                "model": model, "messages": messages, "tools": tools,
                "tool_choice": "auto", "temperature": 0.2, "max_tokens": 1500})
            resp.raise_for_status()
            msg = resp.json()["choices"][0]["message"]
            if not msg.get("tool_calls"):
                return {"mode": "llm", "answer": msg.get("content") or "", "tool_calls": calls,
                        "model": f"groq/{model}"}
            messages.append({"role": "assistant", "content": msg.get("content") or "",
                             "tool_calls": msg["tool_calls"]})
            for tc in msg["tool_calls"]:
                fn = tc["function"]
                try:
                    args = json.loads(fn.get("arguments") or "{}") or {}
                except json.JSONDecodeError:
                    args = {}
                out = _run(fn["name"], args, asset_id, calls, on_event)
                messages.append({"role": "tool", "tool_call_id": tc["id"],
                                 "content": json.dumps(out, default=str)[:8000]})
    finally:
        if client is None:
            http.close()
    return {"mode": "llm", "answer": "Stopped: tool-call limit reached.", "tool_calls": calls,
            "model": f"groq/{model}"}


def _llm_available() -> bool:
    if not os.getenv("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def _llm_answer(question: str, asset_id: str | None, on_event: OnEvent = None) -> dict:
    import anthropic

    client = anthropic.Anthropic()
    tools = [{"name": n, "description": s["description"], "input_schema": s["schema"]}
             for n, s in TOOL_SPECS.items()]
    system = _system(asset_id)
    messages: list[dict] = [{"role": "user", "content": question}]
    calls: list[dict] = []
    for _ in range(MAX_STEPS):
        resp = client.messages.create(model=MODEL, max_tokens=1500, system=system,
                                      tools=tools, messages=messages)
        if resp.stop_reason != "tool_use":
            text = "".join(b.text for b in resp.content if b.type == "text")
            return {"mode": "llm", "answer": text, "tool_calls": calls}
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in resp.content:
            if block.type == "tool_use":
                out = _run(block.name, dict(block.input), asset_id, calls, on_event)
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


class _Inventory:
    """What the offline router needs to know about the asset's instruments."""

    def __init__(self, asset_id: str):
        res = run_tool("list_sensors", {"asset_id": asset_id})
        self.sensors = {s["code"]: s for s in res.get("sensors", [])}
        self.drivers = sorted({d for s in self.sensors.values() if s["role"] == "driver"
                               for d in [_KIND_DRIVER.get(s["kind"])] if d})

    def unit(self, code: str) -> str:
        return self.sensors[code]["unit"]

    def drivers_of(self, code: str) -> list[str]:
        return [d for d in self.sensors[code]["drivers"] if d in self.drivers]


_KIND_DRIVER = {"rain_gauge": "rainfall", "water_level": "water_level",
                "air_temperature": "temperature", "excavation_progress": "excavation",
                "traffic_load": "traffic"}


def _describe(asset_id: str, sid: str, intent: str, ql: str, inv: _Inventory, call) -> str:
    """One sentence per sensor for the chosen intent."""
    unit = inv.unit(sid)
    a = {"asset_id": asset_id, "sensor_id": sid}
    if intent == "rca":
        r = call("root_cause_analysis", **a)
        if "error" in r:
            return f"{sid}: {r['error']}"
        evidence = " ".join(f"({i + 1}) {e}" for i, e in
                            enumerate(r["hypotheses"][0]["evidence_for"][:3]))
        return f"{r['summary']} Evidence: {evidence}"
    if intent == "lag":
        asked = _driver(ql)
        drivers = [asked] if asked else inv.drivers_of(sid)
        parts = []
        for d in drivers:
            r = call("analyze_lag", **a, driver=d)
            if "error" in r:
                parts.append(f"{d}: {r['error']}")
            elif r["accepted"]:
                parts.append(f"lags {d} by about {r['lag_hours']:.0f} h "
                             f"({r['agreement']} methods agree)")
            else:
                parts.append(f"{d} lag inconclusive (methods disagree, {r['agreement']})")
        return f"{sid}: " + ("; ".join(parts) or "no driver to compare with") + "."
    if intent == "hysteresis":
        asked = _driver(ql)
        load = asked or next((d for d in ("water_level", "temperature", "traffic",
                                          "excavation", "rainfall") if d in inv.drivers),
                             "water_level")
        r = call("analyze_hysteresis", **a, load=load)
        m = r.get("metrics") or {}
        if not m:
            return f"{sid}: {r.get('note') or r.get('error', 'no hysteresis result')}"
        return (f"{sid} vs {load}: {m['n_cycles']:.0f} cycles, normalised loop area "
                f"{m['normalized_loop_area']}, equivalent damping {m['equivalent_damping_ratio']}"
                f", secant stiffness {m['secant_stiffness']} {unit} per unit load, residual per "
                f"cycle {m['residual_per_cycle_mean']} {unit}.")
    if intent == "changepoint":
        r = call("detect_changepoints", **a, on="residual")
        if "error" in r:
            return f"{sid}: {r['error']}"
        cps = r.get("changepoints", [])
        return (f"{sid}: behaviour changed (beyond what the loads explain) on "
                f"{', '.join(c[:10] for c in cps)}." if cps else
                f"{sid}: no changepoint beyond what the loads explain.")
    if intent == "forecast":
        r = call("forecast", **a, horizon_hours=72)
        if "error" in r:
            return f"{sid}: {r['error']}"
        last = r["points"][-1]
        return (f"{sid}: in 72 h about {last['yhat']} {unit} (90% conformal interval "
                f"{last['lower']} to {last['upper']}).")
    if intent == "quality":
        r = call("check_data_quality", **a)
        if "error" in r:
            return f"{sid}: {r['error']}"
        return f"{sid}: data-quality issues: {', '.join(r['issues']) or 'none'}."
    h = call("health_check", **a)
    if "error" in h:
        return f"{sid}: {h['error']}"
    return f"{sid}: {h['status']} - {'; '.join(h['reasons']) or 'behaving as the loads predict'}."


def _offline_answer(question: str, asset_id: str | None, on_event: OnEvent = None) -> dict:
    ql = question.lower()
    calls: list[dict] = []
    lines: list[str] = []

    def call(name: str, **args) -> dict:
        return _run(name, args, None, calls, on_event)

    inv = _Inventory(asset_id) if asset_id else None
    ids = [i.upper() for i in SENSOR_ID.findall(question)]
    ids = [i for i in dict.fromkeys(ids) if inv and i in inv.sensors]
    unknown = [i.upper() for i in SENSOR_ID.findall(question)
               if not inv or i.upper() not in inv.sensors]

    intent = _intent(ql)
    if asset_id and not ids and any(w in ql for w in FLEET_WORDS):
        st = call("asset_status", asset_id=asset_id)
        if "error" in st:
            lines.append(st["error"])
        else:
            c = st["counts"]
            lines.append(f"{asset_id}: {c['ALERT']} ALERT, {c['WATCH']} WATCH, {c['OK']} OK"
                         + (f", {c['UNKNOWN']} UNKNOWN" if c.get("UNKNOWN") else "") + ".")
            lines += [f"{r['code']}: {r['status']} - {'; '.join(r['reasons'])}."
                      for r in st["sensors"] if r["status"] not in ("OK",)]
    for sid in ids:
        lines.append(_describe(asset_id, sid, intent, ql, inv, call))
    if unknown and asset_id:
        lines.append(f"Not on {asset_id}: {', '.join(dict.fromkeys(unknown))}.")

    sources: list[dict] = []
    needs_kb = (not ids and not lines) or (any(w in ql for w in KNOWLEDGE_WORDS)
                                            and intent in ("health", "quality"))
    if needs_kb:
        # Instrument codes mean nothing to the runbooks; translate them to the instrument kind.
        def kind_of(mo: re.Match) -> str:
            code = mo.group(0).upper()
            return inv.sensors[code]["kind"].replace("_", " ") if inv and code in \
                inv.sensors else ""

        res = call("research", question=SENSOR_ID.sub(kind_of, question))
        sources = [{"source": c["source"], "heading": c["heading"], "score": c.get("score")}
                   for c in res.get("citations", [])]
        if res.get("answer"):
            lines.append(f"Guidance: {res['answer']}")
    if not lines:
        example = next(iter(sorted(inv.sensors)), "PZ-01") if inv else "PZ-01"
        lines.append(f"I couldn't find relevant data or guidance. Try naming an instrument, "
                     f"e.g. {example}.")
    return {"mode": "offline", "answer": "\n".join(lines), "tool_calls": calls,
            "sources": sources}


def answer(question: str, asset_id: str | None = None, on_event: OnEvent = None) -> dict:
    llm = (_groq_answer if os.getenv("GROQ_API_KEY")
           else _llm_answer if _llm_available() else None)
    if llm:
        try:
            return llm(question, asset_id, on_event)
        except Exception as exc:  # network/API failure -> degrade gracefully
            result = _offline_answer(question, asset_id, on_event)
            result["note"] = f"LLM unavailable ({type(exc).__name__}); used offline router."
            return result
    return _offline_answer(question, asset_id, on_event)

