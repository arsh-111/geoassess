"""Deterministic report narrative from the platform's own analyses (pure).

Every sentence is built from the facts passed in, so every number in it can be traced to an
analysis. The assistant may only rephrase these sentences (see ``llm.py``)."""

from __future__ import annotations

import re
from collections import Counter

REVIEW_NOTE = ("Generated automatically from the platform's analyses. An engineer must review it "
               "before it is relied on or sent.")


def _date(iso) -> str:
    return str(iso)[:10] if iso else "unknown date"


def status_sections(report: dict, zones: list[dict]) -> list[dict]:
    """Sections of the status report. ``report``: ``FieldReport`` dict; ``zones``: ``ZoneState``
    dicts."""
    sensors = [x for x in report["sensors"] if x["role"] != "driver"]
    stat = Counter(x["statistical_signal"] for x in sensors)
    designed = [x for x in sensors if x.get("design_rank") is not None]
    top = max((x["design_rank"] for x in designed), default=None)
    at_top = sorted(x["code"] for x in designed if x["design_rank"] == top) if top else []
    level = next((x["design_level"] for x in designed if x["design_rank"] == top), None)

    summary = [f"{report['asset_name']} has {len(sensors)} response instruments. Statistical "
               f"signal: {stat.get('ALERT', 0)} ALERT, {stat.get('WATCH', 0)} WATCH, "
               f"{stat.get('OK', 0)} OK and {stat.get('UNKNOWN', 0)} UNKNOWN."]
    if not designed:
        summary.append("No instrument has a TARP plan, so there is no design signal.")
    elif not top:
        summary.append(f"All {len(designed)} instruments with a TARP plan are at the normal "
                       "level.")
    else:
        summary.append(f"Highest TARP level: {level} on {', '.join(at_top)}.")
    shift = [x["code"] for x in sensors if x.get("early_warning")]
    if shift:
        summary.append(f"Adaptive shift alarms on {', '.join(sorted(shift))}.")

    ranked = sorted(zones, key=lambda z: -(z.get("criticality") or 0))
    zone_lines = []
    for z in ranked:
        bits = [f"statistical {z['statistical_signal']}"]
        if z.get("design_level"):
            bits.append(f"TARP {z['design_level']}")
        if z.get("max_abs_z") is not None:
            bits.append(f"largest departure {z['max_abs_z']:.1f} sigma")
        if z.get("early_warning"):
            bits.append(f"shift alarms on {', '.join(z['early_warning'])}")
        crit = (f"criticality {z['criticality']:.0f} ({z['criticality_band']})"
                if z.get("criticality") is not None else "criticality not available")
        zone_lines.append(f"Zone {z['zone']}: {crit}; {', '.join(bits)}.")
    if not zone_lines:
        zone_lines = ["No zones are defined."]

    esc = report["open_escalations"]
    if esc:
        esc_lines = [f"{len(esc)} escalation(s) open."] + [
            f"{e['sensor_code']}: {e['level']} since {_date(e['triggered_at'])}, "
            f"{e['status']}, assigned to {e['assignee_role'] or 'no role'}"
            + (" (replayed history)." if e.get("historical") else ".")
            for e in esc[:20]]
        if len(esc) > 20:
            esc_lines.append(f"{len(esc) - 20} more are listed in the platform.")
    else:
        esc_lines = ["No escalation is open."]

    ver = report["verifications"]
    if ver:
        causes = ", ".join(f"{k} ({v})" for k, v in sorted(report["cause_counts"].items()))
        ver_lines = [f"{len(ver)} alert(s) were acknowledged or verified in the field."
                     + (f" Confirmed causes: {causes}." if causes else "")]
    else:
        ver_lines = ["No alert has been acknowledged or verified in the field yet."]

    src = f" Source: {report['source_ref']}." if report.get("source_ref") else ""
    data_lines = [f"Data origin: {report['data_origin']}.{src} Generated "
                  f"{_date(report['generated_at'])}; the audit log holds "
                  f"{report['audit_events']} event(s) for this asset.", REVIEW_NOTE]
    return [
        {"heading": "Summary", "text": " ".join(summary)},
        {"heading": "Zones", "text": " ".join(zone_lines)},
        {"heading": "Escalations", "text": " ".join(esc_lines)},
        {"heading": "Field verification", "text": " ".join(ver_lines)},
        {"heading": "Data and review", "text": " ".join(data_lines)},
    ]


_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _norm(n: str) -> str:
    n = n.replace(",", ".")
    return n.rstrip("0").rstrip(".") if "." in n else n.lstrip("0") or "0"


def numbers(text: str) -> set[str]:
    return {_norm(m) for m in _NUM.findall(text)}


def foreign_numbers(rewritten: str, source: str) -> set[str]:
    """Numbers in ``rewritten`` that do not appear in ``source`` (empty = the guard passes)."""
    return numbers(rewritten) - numbers(source)
