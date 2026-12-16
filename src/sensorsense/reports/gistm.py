"""GISTM compliance pack (v0.8): what the platform records against the monitoring-related
requirements of the Global Industry Standard on Tailings Management (pure).

The requirement texts live in ``knowledge/gistm/monitoring_requirements.json``: paraphrases,
not quotations, to be verified and edited against the official Standard. Each requirement
lists checks; each check turns platform facts into a status and a sentence of evidence:

    evidence        the platform holds records that support the requirement
    partial         some records, with a named gap
    gap             no supporting record in the platform
    organisational  outside what a monitoring platform can show (reviews, governance)

The pack shows evidence for the people who assess conformance; it never states conformance.
"""

from __future__ import annotations

import json
from pathlib import Path

MAP_FILE = Path(__file__).resolve().parents[3] / "knowledge" / "gistm" / \
    "monitoring_requirements.json"
DISCLAIMER = ("This pack lists what the monitoring platform records against paraphrased GISTM "
              "monitoring requirements. It is not a conformance assessment or certification: "
              "conformance is assessed by the Operator, the Engineer of Record and independent "
              "reviewers against the official Standard.")
ORDER = {"gap": 0, "partial": 1, "evidence": 2, "organisational": 3}


def load_map(path: Path | None = None) -> dict:
    return json.loads(Path(path or MAP_FILE).read_text(encoding="utf-8"))


def _pct(x: float) -> str:
    return f"{100 * x:.0f} %"


def _check(name: str, f: dict) -> tuple[str, str]:
    n = f["n_response"]
    if name == "instrument_coverage":
        kinds = ", ".join(f"{k} {v}" for k, v in sorted(f["kinds"].items()))
        st = "evidence" if n >= 3 and len(f["kinds"]) >= 2 else ("partial" if n else "gap")
        return st, f"{n} response instruments ({kinds or 'none'})."
    if name == "zone_coverage":
        z = f["zones"]
        st = "evidence" if len(z) >= 2 else ("partial" if z else "gap")
        return st, f"{len(z)} monitored zone(s): {', '.join(z) or 'none'}."
    if name == "data_completeness":
        c = f["completeness"]
        if not c:
            return "gap", "No readings in the last 30 days."
        low = sorted(k for k, v in c.items() if v < 0.9)
        st = "evidence" if not low else "partial"
        return st, (f"Median completeness over 30 days {_pct(sorted(c.values())[len(c) // 2])}"
                    + (f"; below 90 %: {', '.join(low)}." if low else "; all at least 90 %."))
    if name == "calibrations":
        k = f["calibrations"]
        return ("evidence" if k else "partial",
                f"{k} calibration record(s) on file." if k else
                "No calibration records on file (data-quality checks still run).")
    if name == "tarp_coverage":
        t = f["n_tarp"]
        st = "evidence" if n and t == n else ("partial" if t else "gap")
        return st, f"{t} of {n} response instruments have TARP levels."
    if name == "design_envelopes":
        e = f["n_envelope"]
        return ("evidence" if e else "partial",
                f"{e} instrument(s) have a design-predicted envelope.")
    if name == "evaluation_running":
        last = f.get("last_evaluation")
        return (("evidence", f"Automatic evaluation enabled; last cycle {last}.") if
                f["scheduler"] and last else
                ("partial", "Automatic evaluation is disabled or has not run yet; analyses run "
                            "on demand."))
    if name == "escalation_handling":
        o, c, late = f["esc_open"], f["esc_closed"], f["esc_overdue"]
        st = "partial" if late else "evidence"
        return st, (f"{o} open and {c} closed escalation(s); {late} past their deadline without "
                    "acknowledgement.")
    if name == "scheduled_reports":
        s_, last = f["report_schedules"], f.get("last_report")
        st = "evidence" if s_ and last else ("partial" if s_ else "gap")
        return st, (f"{s_} report schedule(s); last generated report "
                    f"{last or 'none yet'}.")
    if name == "response_roles":
        r = f["roles"]
        return ("evidence" if r else "gap",
                f"Responsible roles in the TARP levels: {', '.join(r) or 'none'}.")
    if name == "notifications":
        names = f["notifiers"]
        real = [x for x in names if x != "log"]
        return ("evidence" if real else "partial",
                f"Notifiers configured: {', '.join(names) or 'none'}"
                + ("" if real else " (log only: nobody is messaged)") + ".")
    if name == "audit_trail":
        return ("evidence" if f["audit_events"] else "gap",
                f"{f['audit_events']} audit event(s) recorded (append-only).")
    if name == "field_verification":
        v = f["verifications"]
        return ("evidence" if v else "partial",
                f"{v} alert(s) acknowledged or verified in the field.")
    if name == "organisational":
        return "organisational", ("Outside the platform: record the reviews and their "
                                  "outcomes in the Operator's management system.")
    raise ValueError(f"unknown GISTM check {name!r}")


def evaluate(req_map: dict, facts: dict) -> list[dict]:
    """One row per requirement: worst status of its checks and the evidence sentences."""
    rows = []
    for r in req_map["requirements"]:
        results = [_check(c, facts) for c in r["checks"]]
        status = min((st for st, _ in results), key=ORDER.__getitem__)
        rows.append({"id": r["id"], "principle": r["principle"], "paraphrase": r["paraphrase"],
                     "status": status, "evidence": " ".join(t for _, t in results)})
    return rows


def sections(req_map: dict, rows: list[dict], asset_name: str) -> list[dict]:
    count = {k: sum(r["status"] == k for r in rows) for k in ORDER}
    summary = (f"{asset_name}: {len(rows)} monitoring-related requirements checked. "
               f"Evidence {count['evidence']}, partial {count['partial']}, gap {count['gap']}, "
               f"organisational {count['organisational']}.")
    out = [{"heading": "Summary", "text": summary},
           {"heading": "Scope and limits", "text": f"{DISCLAIMER} {req_map['status']}"}]
    for r in sorted(rows, key=lambda r: ORDER[r["status"]]):
        out.append({"heading": f"Requirement {r['id']} — {r['status']}",
                    "text": f"{r['paraphrase']} Platform record: {r['evidence']}"})
    return out
