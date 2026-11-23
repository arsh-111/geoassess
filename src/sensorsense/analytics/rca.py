"""Root cause analysis (RCA) for an instrument that looks abnormal.

The approach mirrors how a surveillance engineer reasons, made explicit and auditable:

    1. Gather evidence, each item a plain-language finding backed by numbers:
         - is the change explained by the loads (reservoir, rain, season)?   baseline
         - when did it start, and was it abrupt or gradual?                  changepoint, quality
         - is the instrument itself suspect (stuck, spikes, step, gaps)?     quality
         - do neighbouring instruments in the same zone agree?               spatial check
         - what do related instruments say (seepage vs pore pressure,
           pore pressure vs movement)?                                       physical signatures
    2. Score a fixed catalogue of hypotheses: each evidence item adds weight to the
       hypotheses it supports and subtracts from those it contradicts.
    3. Rank the hypotheses and report "support": each score's share of the positive total,
       with the evidence for and against and the recommended actions.

The rules are deliberately transparent: every point of every score can be traced to a
finding, which matters more in safety work than a slightly better black-box classifier.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .. import data
from .changepoint import detect_changepoints
from .health import RECENT_DAYS, WATCH_SIGMAS, assess, get_baseline

PIEZOMETRIC_KINDS = {"piezometer"}
DEFORMATION_KINDS = {"inclinometer", "gnss"}
SEEPAGE_KINDS = {"seepage_weir"}

# Structural hypotheses that a given instrument type can actually indicate.
STRUCTURAL_BY_KIND = {
    **{k: ("drain_blockage", "internal_erosion") for k in PIEZOMETRIC_KINDS | SEEPAGE_KINDS},
    **{k: ("pore_pressure_driven_movement",) for k in DEFORMATION_KINDS},
}


@dataclass(frozen=True)
class Hypothesis:
    hypothesis_id: str
    title: str
    category: str                  # structural | instrument | telemetry | environmental
    actions: tuple[str, ...]
    runbook_query: str             # used by the tool layer to cite the runbooks


HYPOTHESES: dict[str, Hypothesis] = {h.hypothesis_id: h for h in [
    Hypothesis("normal_load_response", "Normal response to reservoir, rainfall and season",
               "environmental",
               ("No action beyond routine monitoring.",),
               "rainfall response returns to baseline reservoir correlation"),
    Hypothesis("drain_blockage", "Blocked or clogged drainage (toe drain / filter)", "structural",
               ("Inspect and flush the toe drain outlets and check the filter.",
                "Increase reading frequency of nearby piezometers and the seepage weir.",
                "Notify the dam safety engineer; compare against design pore pressures."),
               "blocked drains pore pressure rising seepage decreasing"),
    Hypothesis("internal_erosion", "Internal erosion / new seepage path", "structural",
               ("Inspect seepage for turbidity (fines) immediately.",
                "Escalate to the dam safety engineer; prepare the emergency action plan.",),
               "internal erosion seepage increasing turbid"),
    Hypothesis("pore_pressure_driven_movement",
               "Slope movement driven by rising pore pressure", "structural",
               ("Correlate displacement with nearby piezometers; take manual inclinometer "
                "readings.", "Assess slope stability with the measured pore pressures."),
               "slope movement inclinometer pore pressure acceleration"),
    Hypothesis("calibration_offset", "Instrument offset (re-zeroing, logger swap, cable)",
               "instrument",
               ("Check the maintenance log for work on this instrument at the step date.",
                "Take a manual reading and correct the offset; do not use data across the step "
                "uncorrected."),
               "calibration offset step change after maintenance"),
    Hypothesis("stuck_sensor", "Stuck sensor or frozen logger", "instrument",
               ("Check power and logger status; take a manual reading.",
                "Replace the sensor if the manual reading differs."),
               "stuck sensor flatline constant value"),
    Hypothesis("telemetry_spikes", "Telemetry corruption (isolated spikes)", "telemetry",
               ("Check radio / communication logs; filter the spikes.",),
               "telemetry spikes interference corrupt readings"),
    Hypothesis("instrument_drift", "Slow instrument drift (no physical corroboration)",
               "instrument",
               ("Verify with a manual reading or a redundant instrument.",
                "Recalibrate if confirmed."),
               "sensor drift electronic verification manual reading"),
]}


@dataclass
class Evidence:
    name: str
    finding: str
    weights: dict[str, float] = field(default_factory=dict)  # hypothesis -> +support/-against
    data: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- evidence
def _recent_z(sensor_id: str) -> float:
    return float(get_baseline(sensor_id).residual_z().tail(RECENT_DAYS).mean())


def _attribution(sensor_id: str) -> dict:
    """Split the recent change (last 30 d vs the reference period) into load groups."""
    fit = get_baseline(sensor_id)
    f = fit.frame
    ref, recent = f.loc[: fit.reference_end], f.tail(RECENT_DAYS)
    parts = {c.removeprefix("contribution_"): float(recent[c].mean() - ref[c].mean())
             for c in f.columns if c.startswith("contribution_")}
    parts["unexplained"] = float(recent["residual"].mean() - ref["residual"].mean())
    total = float(recent["observed"].mean() - ref["observed"].mean())
    magnitude = sum(abs(v) for v in parts.values()) or 1.0
    return {"total_change": round(total, 3),
            "parts": {k: round(v, 3) for k, v in parts.items()},
            "unexplained_share": round(abs(parts["unexplained"]) / magnitude, 3)}


def _onset(sensor_id: str) -> str | None:
    """First changepoint of the recent anomaly in the baseline residual."""
    fit = get_baseline(sensor_id)
    cps = detect_changepoints(fit.frame["residual"], "level", sigma=fit.residual_sigma,
                              rho=fit.residual_rho)["changepoints"]
    recent_start = fit.frame.index[-1] - pd.Timedelta(days=240)
    recent = [c for c in cps if pd.Timestamp(c) >= recent_start]
    return recent[0] if recent else None


def _related_instruments(sensor_id: str) -> list[str]:
    """Spatial neighbours, plus instruments related regardless of distance: a seepage weir
    collects drain flow from the whole section, so it is related to every piezometer."""
    kind = data.spec(sensor_id).kind
    related = list(data.neighbours(sensor_id))
    if kind in PIEZOMETRIC_KINDS | SEEPAGE_KINDS:
        partner = SEEPAGE_KINDS if kind in PIEZOMETRIC_KINDS else PIEZOMETRIC_KINDS
        related += [s for s in data.list_sensor_ids(include_drivers=False)
                    if data.spec(s).kind in partner and s not in related and s != sensor_id]
    return related


def _neighbour_states(sensor_id: str) -> list[dict]:
    out = []
    for nid in _related_instruments(sensor_id):
        a = assess(nid)
        out.append({"sensor_id": nid, "kind": data.spec(nid).kind, "status": a["status"],
                    "residual_z_30d": a.get("residual_z_30d"),
                    "quality_issues": a["quality"]["issues"],
                    "step": a["quality"]["step"]})
    return out


def gather_evidence(sensor_id: str) -> tuple[list[Evidence], dict]:
    sp = data.spec(sensor_id)
    health = assess(sensor_id)
    q = health["quality"]
    z = health["residual_z_30d"]
    anomalous = abs(z) >= WATCH_SIGMAS or health["residual_trend"]["significant"]
    ev: list[Evidence] = []

    # 1. Is the behaviour explained by the loads?
    attribution = _attribution(sensor_id)
    if not anomalous:
        ev.append(Evidence("load_explained",
                           f"Readings match the load-based expectation (residual {z:+.1f} sigma); "
                           f"{100 * (1 - attribution['unexplained_share']):.0f}% of the recent "
                           f"change is explained by reservoir, rain and season.",
                           {"normal_load_response": 4.0, "drain_blockage": -2.0,
                            "internal_erosion": -2.0, "pore_pressure_driven_movement": -2.0,
                            "instrument_drift": -1.0}, attribution))
    else:
        ev.append(Evidence("unexplained_change",
                           f"The loads do not explain the recent behaviour: residual {z:+.1f} "
                           f"sigma, {100 * attribution['unexplained_share']:.0f}% of the recent "
                           f"change unexplained.",
                           {"normal_load_response": -4.0}, attribution))

    # 2. Instrument and telemetry checks.
    if q["flatline"]:
        ev.append(Evidence("flatline", f"Value frozen at {q['flatline']['value']} for "
                           f"{q['flatline']['hours']} h since {q['flatline']['since']}.",
                           {"stuck_sensor": 5.0, "normal_load_response": -1.0}, q["flatline"]))
    if q["spikes"]:
        ev.append(Evidence("spikes", f"{len(q['spikes'])} isolated spike(s) that return to the "
                           f"previous level immediately.",
                           {"telemetry_spikes": 3.0 + (1.0 if not anomalous else 0.0),
                            "normal_load_response": -1.0},
                           {"spikes": q["spikes"]}))
    onset = _onset(sensor_id) if anomalous else None
    if q["step"]:
        ev.append(Evidence("abrupt_step", f"Abrupt permanent step of {q['step']['size']:+} "
                           f"{sp.unit} at {q['step']['timestamp']} (one reading to the next).",
                           {"calibration_offset": 3.0, "drain_blockage": -1.0,
                            "instrument_drift": -1.0}, q["step"]))
    elif anomalous and onset:
        ev.append(Evidence("gradual_onset", f"Gradual departure starting around {onset[:10]} "
                           f"(changepoint in the residual), no abrupt step.",
                           {"calibration_offset": -2.0, "stuck_sensor": -1.0},
                           {"onset": onset}))

    # 3. Spatial corroboration by neighbouring instruments.
    neighbours = _neighbour_states(sensor_id)
    if anomalous:
        same_sign = [n for n in neighbours if n["residual_z_30d"] is not None
                     and n["kind"] == sp.kind and abs(n["residual_z_30d"]) >= WATCH_SIGMAS
                     and np.sign(n["residual_z_30d"]) == np.sign(z) and not n["step"]]
        if q["step"]:
            step_day = pd.Timestamp(q["step"]["timestamp"])
            stepped_together = [n for n in neighbours if n["step"] and abs(
                pd.Timestamp(n["step"]["timestamp"]) - step_day) <= pd.Timedelta(days=2)]
            if stepped_together:
                ev.append(Evidence("neighbour_step", "Neighbouring instruments stepped at the "
                                   "same time, pointing to a real event, not one instrument.",
                                   {"calibration_offset": -3.0},
                                   {"neighbours": [n["sensor_id"] for n in stepped_together]}))
            else:
                ev.append(Evidence("isolated_step", "No neighbouring instrument shows a step at "
                                   "that time: the change is confined to this instrument.",
                                   {"calibration_offset": 2.0}, {}))
        elif same_sign:
            ev.append(Evidence("neighbour_corroboration",
                               f"{len(same_sign)} neighbouring {sp.kind}(s) show the same "
                               f"unexplained change: "
                               + ", ".join(f"{n['sensor_id']} ({n['residual_z_30d']:+.1f} sigma)"
                                           for n in same_sign) + ".",
                               {"instrument_drift": -2.0,
                                **{h: 1.0 for h in STRUCTURAL_BY_KIND.get(sp.kind, ())}},
                               {"neighbours": same_sign}))
        elif not q["flatline"]:
            ev.append(Evidence("no_corroboration", "No neighbouring instrument of the same type "
                               "shows a similar change.",
                               {"instrument_drift": 1.5}, {}))

    # 4. Physical signatures between related instrument types.
    ev += _physical_signatures(sensor_id, z, anomalous, neighbours)
    context = {"health": health, "attribution": attribution, "onset": onset,
               "neighbours": neighbours}
    return ev, context


def _physical_signatures(sensor_id: str, z: float, anomalous: bool,
                         neighbours: list[dict]) -> list[Evidence]:
    kind = data.spec(sensor_id).kind
    by_kind: dict[str, list[dict]] = {}
    for n in neighbours:
        if n["residual_z_30d"] is not None and not n["step"] and "flatline" not in \
                n["quality_issues"]:
            by_kind.setdefault(n["kind"], []).append(n)
    out: list[Evidence] = []
    if not anomalous:
        return out

    def strongest(kinds: set[str]) -> dict | None:
        cands = [n for k in kinds for n in by_kind.get(k, [])]
        return max(cands, key=lambda n: abs(n["residual_z_30d"])) if cands else None

    if kind in PIEZOMETRIC_KINDS and z > 0:
        weir = strongest(SEEPAGE_KINDS)
        if weir and weir["residual_z_30d"] <= -WATCH_SIGMAS:
            out.append(Evidence("pressure_up_seepage_down",
                                f"Pore pressure rising while seepage at {weir['sensor_id']} is "
                                f"falling ({weir['residual_z_30d']:+.1f} sigma): water is being "
                                f"held back instead of drained.",
                                {"drain_blockage": 4.0, "internal_erosion": -3.0}, weir))
        elif weir and weir["residual_z_30d"] >= WATCH_SIGMAS:
            out.append(Evidence("pressure_up_seepage_up",
                                f"Pore pressure and seepage at {weir['sensor_id']} both rising "
                                f"({weir['residual_z_30d']:+.1f} sigma): a new or enlarged "
                                f"seepage path.", {"internal_erosion": 4.0, "drain_blockage": -2.0},
                                weir))
    if kind in SEEPAGE_KINDS:
        pz = strongest(PIEZOMETRIC_KINDS)
        if pz and z <= -WATCH_SIGMAS and pz["residual_z_30d"] >= WATCH_SIGMAS:
            out.append(Evidence("seepage_down_pressure_up",
                                f"Seepage falling while pore pressure at {pz['sensor_id']} rises "
                                f"({pz['residual_z_30d']:+.1f} sigma).",
                                {"drain_blockage": 4.0, "internal_erosion": -3.0}, pz))
        elif pz and z >= WATCH_SIGMAS and pz["residual_z_30d"] >= WATCH_SIGMAS:
            out.append(Evidence("seepage_up_pressure_up",
                                f"Seepage and pore pressure at {pz['sensor_id']} both rising.",
                                {"internal_erosion": 4.0}, pz))
    if kind in DEFORMATION_KINDS and z > 0:
        pz = strongest(PIEZOMETRIC_KINDS)
        if pz and pz["residual_z_30d"] >= WATCH_SIGMAS:
            out.append(Evidence("movement_with_pressure",
                                f"Displacement accelerating while pore pressure at "
                                f"{pz['sensor_id']} is {pz['residual_z_30d']:+.1f} sigma above "
                                f"expectation: reduced effective stress in the slope.",
                                {"pore_pressure_driven_movement": 4.0, "instrument_drift": -2.0},
                                pz))
    return out


# --------------------------------------------------------------------------- scoring
def score(evidence: list[Evidence]) -> list[dict]:
    totals = {h: 0.0 for h in HYPOTHESES}
    support: dict[str, list[str]] = {h: [] for h in HYPOTHESES}
    against: dict[str, list[str]] = {h: [] for h in HYPOTHESES}
    for e in evidence:
        for h, w in e.weights.items():
            totals[h] += w
            (support if w > 0 else against)[h].append(e.finding)
    positive = sum(max(v, 0.0) for v in totals.values()) or 1.0
    ranked = sorted(totals, key=lambda h: totals[h], reverse=True)
    return [{"hypothesis": h, "title": HYPOTHESES[h].title,
             "category": HYPOTHESES[h].category, "score": round(totals[h], 2),
             "support": round(max(totals[h], 0.0) / positive, 2),
             "evidence_for": support[h], "evidence_against": against[h],
             "recommended_actions": list(HYPOTHESES[h].actions)}
            for h in ranked if totals[h] > 0 or h == ranked[0]]


def analyze_root_cause(sensor_id: str) -> dict:
    """Full RCA for one instrument: evidence, ranked hypotheses and a one-line summary."""
    if data.spec(sensor_id).role == "driver":
        raise ValueError(f"{sensor_id} measures a driver; RCA applies to response instruments")
    evidence, ctx = gather_evidence(sensor_id)
    ranked = score(evidence)
    top = ranked[0]
    summary = (f"{sensor_id} is {ctx['health']['status']}. Most likely cause: {top['title']} "
               f"(support {top['support']:.0%} of the evidence score).")
    return {"sensor_id": sensor_id, "status": ctx["health"]["status"], "summary": summary,
            "most_likely": top["hypothesis"], "hypotheses": ranked,
            "evidence": [{"name": e.name, "finding": e.finding, "weights": e.weights}
                         for e in evidence],
            "attribution": ctx["attribution"], "onset": ctx["onset"],
            "neighbours": [{k: n[k] for k in ("sensor_id", "kind", "status", "residual_z_30d")}
                           for n in ctx["neighbours"]],
            "runbook_query": HYPOTHESES[top["hypothesis"]].runbook_query}
