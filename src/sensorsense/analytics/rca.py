"""Root cause analysis (RCA) for an instrument that looks abnormal.

The approach mirrors how a monitoring engineer reasons, made explicit and auditable:

    1. Gather evidence, each item a plain-language finding backed by numbers:
         - is the change explained by the loads (water, rain, season, excavation, traffic)?
         - when did it start, and was it abrupt or gradual?          changepoint, quality
         - is the instrument itself suspect (stuck, spikes, step)?   quality
         - do neighbouring instruments in the same zone agree?       spatial check
         - what do related instruments say (seepage vs pore pressure, pore pressure vs
           movement, groundwater vs settlement, excavation vs movement)?
         - how is the movement evolving (accelerating rate)?
    2. Score the catalogue hypotheses (``contracts.catalog.RCA_HYPOTHESES``) that apply to the
       asset type: each evidence item adds weight to the hypotheses it supports and subtracts
       from those it contradicts.
    3. Rank and report "support": each score's share of the positive total, with the evidence
       for and against and the recommended actions.

Every point of every score can be traced to a finding, which matters more in safety work than
a slightly better black-box classifier.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..contracts.catalog import RCA_HYPOTHESES
from . import tarp
from .accessor import AssetData
from .changepoint import detect_changepoints
from .health import RECENT_DAYS, WATCH_SIGMAS, assess, get_baseline
from .quality import step_at

PIEZOMETRIC_KINDS = {"piezometer", "standpipe"}
SEEPAGE_KINDS = {"seepage_weir"}
HYDRAULIC_KINDS = PIEZOMETRIC_KINDS | SEEPAGE_KINDS
DEFORMATION_KINDS = {"inclinometer", "gnss", "prism", "extensometer", "settlement_point",
                     "tiltmeter", "convergence"}
SETTLEMENT_KINDS = {"settlement_point", "gnss", "extensometer", "tiltmeter"}
SLOPE_KINDS = {"prism", "inclinometer", "gnss", "extensometer"}

# v0.6 reduced instruments are judged like the instrument type their reduced series is (a
# profile inclinometer's shear-zone displacement, a VW piezometer's pore pressure). Only the
# analysed instrument's own kind is aliased: as a neighbour or partner they keep their kind, so
# the RCA of every pre-v0.6 instrument is unchanged by their presence.
KIND_ALIAS = {"inclinometer_profile": "inclinometer", "vw_piezometer": "piezometer"}


def own_kind(ad: AssetData, code: str) -> str:
    kind = ad.spec(code).kind
    return KIND_ALIAS.get(kind, kind)


# Structural hypotheses that a given instrument type can actually indicate.
STRUCTURAL_BY_KIND: dict[str, tuple[str, ...]] = {
    **{k: ("drain_blockage", "internal_erosion", "dewatering_failure") for k in PIEZOMETRIC_KINDS},
    **{k: ("drain_blockage", "internal_erosion") for k in SEEPAGE_KINDS},
    # wetting of the downstream face / contact where a seepage path develops (R7)
    "soil_moisture": ("internal_erosion",),
    **{k: ("pore_pressure_driven_movement", "progressive_slope_failure",
           "excavation_induced_movement", "groundwater_drawdown_settlement",
           "subgrade_settlement") for k in DEFORMATION_KINDS},
}

ACTIONS: dict[str, tuple[str, ...]] = {
    "normal_load_response": ("No action beyond routine monitoring.",),
    "drain_blockage": ("Inspect and flush the drain outlets and check the filter.",
                       "Increase reading frequency of nearby piezometers and the seepage weir.",
                       "Notify the responsible safety engineer; compare against design pore "
                       "pressures."),
    "internal_erosion": ("Inspect seepage for turbidity (fines) immediately.",
                         "Escalate to the safety engineer; prepare the emergency action plan."),
    "pore_pressure_driven_movement": ("Correlate displacement with nearby piezometers; take "
                                      "manual inclinometer readings.",
                                      "Assess slope stability with the measured pore "
                                      "pressures."),
    "calibration_offset": ("Check the maintenance log for work on this instrument at the step "
                           "date.", "Take a manual reading and correct the offset; do not use "
                           "data across the step uncorrected."),
    "known_instrument_change": ("Check that the reduction uses the certificate and probe "
                                "valid after the recorded change.",
                                "Take a check reading with the new probe; correct the "
                                "offset at the change if the certificates disagree."),
    "stuck_sensor": ("Check power and logger status; take a manual reading.",
                     "Replace the sensor if the manual reading differs."),
    "telemetry_spikes": ("Check radio / communication logs; filter the spikes.",),
    "instrument_drift": ("Verify with a manual reading or a redundant instrument.",
                         "Recalibrate if confirmed."),
    "progressive_slope_failure": ("Raise the alert level for the affected wall; restrict "
                                  "access below it.", "Increase prism/radar survey frequency "
                                  "and track inverse velocity to estimate time of failure.",
                                  "Notify the geotechnical engineer of record immediately."),
    "dewatering_failure": ("Check dewatering pumps, wells and power supply.",
                           "Compare groundwater levels against the dewatering design; stop "
                           "excavation in the affected area until levels are restored."),
    "excavation_induced_movement": ("Compare movement against the predicted excavation "
                                    "response and trigger levels.",
                                    "Review excavation sequence, support installation and "
                                    "advance rate."),
    "groundwater_drawdown_settlement": ("Check nearby dewatering or pumping and groundwater "
                                        "levels.", "Survey adjacent structures for differential "
                                        "settlement; consider recharge wells."),
    "subgrade_settlement": ("Survey pavement profile and roughness; inspect for rutting and "
                            "cracking.", "Check subgrade drainage; plan maintenance or load "
                            "restrictions."),
}
RUNBOOK_QUERY: dict[str, str] = {
    "normal_load_response": "rainfall response returns to baseline water level correlation",
    "drain_blockage": "blocked drains pore pressure rising seepage decreasing",
    "internal_erosion": "internal erosion seepage increasing turbid",
    "pore_pressure_driven_movement": "slope movement inclinometer pore pressure acceleration",
    "calibration_offset": "calibration offset step change after maintenance",
    "known_instrument_change": "probe swap new calibration certificate step change",
    "stuck_sensor": "stuck sensor flatline constant value",
    "telemetry_spikes": "telemetry spikes interference corrupt readings",
    "instrument_drift": "sensor drift electronic verification manual reading",
    "progressive_slope_failure": "accelerating slope movement inverse velocity failure",
    "dewatering_failure": "dewatering failure groundwater recovering pore pressure",
    "excavation_induced_movement": "excavation induced movement displacement trigger levels",
    "groundwater_drawdown_settlement": "groundwater drawdown settlement consolidation",
    "subgrade_settlement": "pavement subgrade settlement traffic wet",
}


@dataclass(frozen=True)
class Hypothesis:
    hypothesis_id: str
    title: str
    category: str
    actions: tuple[str, ...]
    runbook_query: str


HYPOTHESES: dict[str, Hypothesis] = {
    h: Hypothesis(h, info["title"], info["category"], ACTIONS.get(h, ()),
                  RUNBOOK_QUERY.get(h, info["title"]))
    for h, info in RCA_HYPOTHESES.items()}


def hypotheses_for(asset_type: str) -> list[str]:
    return [h for h, info in RCA_HYPOTHESES.items()
            if "*" in info["applies_to"] or asset_type in info["applies_to"]]


@dataclass
class Evidence:
    name: str
    finding: str
    weights: dict[str, float] = field(default_factory=dict)  # hypothesis -> +support/-against
    data: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- helpers
def _attribution(ad: AssetData, code: str) -> dict:
    """Split the recent change (last 30 d vs the reference period) into load groups."""
    fit = get_baseline(ad, code)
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


def _onset(ad: AssetData, code: str) -> str | None:
    """First changepoint of the recent anomaly in the baseline residual."""
    fit = get_baseline(ad, code)
    cps = detect_changepoints(fit.frame["residual"], "level", sigma=fit.residual_sigma,
                              rho=fit.residual_rho)["changepoints"]
    recent_start = fit.frame.index[-1] - pd.Timedelta(days=240)
    recent = [c for c in cps if pd.Timestamp(c) >= recent_start]
    return recent[0] if recent else None


def _related_instruments(ad: AssetData, code: str) -> list[str]:
    """Spatial neighbours, plus instruments related regardless of distance: a seepage weir
    collects drain flow from a whole section, so it is related to every piezometer."""
    kind = own_kind(ad, code)
    related = list(ad.neighbours(code))
    if kind in HYDRAULIC_KINDS:
        partner = SEEPAGE_KINDS if kind in PIEZOMETRIC_KINDS else PIEZOMETRIC_KINDS
        related += [c for c in ad.list_codes(include_drivers=False)
                    if ad.spec(c).kind in partner and c not in related and c != code]
    if kind in DEFORMATION_KINDS:  # groundwater instruments anywhere on the asset
        related += [c for c in ad.list_codes(include_drivers=False)
                    if ad.spec(c).kind in PIEZOMETRIC_KINDS and c not in related and c != code]
    return related


def _neighbour_states(ad: AssetData, code: str) -> list[dict]:
    out = []
    for nid in _related_instruments(ad, code):
        if not ad.has_data(nid):
            continue
        a = assess(ad, nid)
        q = a.get("quality", {})
        out.append({"sensor_id": nid, "code": nid, "kind": ad.spec(nid).kind,
                    "status": a["status"], "residual_z_30d": a.get("residual_z_30d"),
                    "quality_issues": q.get("issues", []), "step": q.get("step")})
    return out


def _recent_residual(ad: AssetData, code: str, days: int) -> pd.Series:
    return get_baseline(ad, code).frame["residual"].tail(days)


def _corr(a: pd.Series, b: pd.Series) -> float | None:
    frame = pd.concat({"a": a, "b": b}, axis=1).dropna()
    if len(frame) < 20 or frame["a"].std() == 0 or frame["b"].std() == 0:
        return None
    return float(np.corrcoef(frame["a"], frame["b"])[0, 1])


def _acceleration(ad: AssetData, code: str) -> dict | None:
    """Rate of the raw daily series over the last 30 days vs the 90 days before."""
    s = ad.as_series(code, "D").dropna()
    if len(s) < 150:
        return None
    recent, before = s.tail(30), s.iloc[-120:-30]

    def rate(x: pd.Series) -> float:
        return float(np.polyfit(np.arange(len(x)), x.to_numpy(), 1)[0])

    r1, r0 = rate(recent), rate(before)
    noise = float(np.std(np.diff(s.tail(120).to_numpy()))) or 1e-9
    # second half of the recent window faster than the first half too (accelerating)
    r_late, r_early = rate(recent.tail(15)), rate(recent.head(15))
    return {"rate_recent_per_day": round(r1, 4), "rate_before_per_day": round(r0, 4),
            "ratio": round(abs(r1) / max(abs(r0), 0.1 * noise / np.sqrt(30)), 2),
            "late_vs_early": round(abs(r_late) / max(abs(r_early), 1e-9), 2),
            "same_direction": bool(np.sign(r1) == np.sign(r0) or abs(r0) < noise / 30),
            "rate_noise": round(noise, 4)}


# --------------------------------------------------------------------------- evidence
def _inverse_velocity(ad: AssetData, code: str, days: int = 30) -> dict | None:
    """Linear fit of 1 / velocity over the last ``days`` (Fukuzono 1985). Velocity is the
    7-day change of the 7-day mean, taken in the direction of the recent movement."""
    s = ad.as_series(code, "D").dropna()
    if len(s) < days + 20:
        return None
    v = (s.rolling(7, min_periods=4).mean().diff(7) / 7).tail(days).dropna()
    if len(v) < days // 2:
        return None
    v = v * np.sign(v.mean())
    if (v > 0).mean() < 0.8:
        return None
    v = v.clip(lower=float(v[v > 0].min()))
    inv = 1.0 / v.to_numpy()
    t = np.arange(len(inv), dtype=float)
    slope, icpt = np.polyfit(t, inv, 1)
    pred = slope * t + icpt
    ss = float(((inv - inv.mean()) ** 2).sum())
    r2 = 1 - float(((inv - pred) ** 2).sum()) / ss if ss else 0.0
    if slope >= 0 or r2 < 0.5:
        return None
    return {"slope": round(float(slope), 4), "r2": round(r2, 3),
            "days_to_zero": round(float(max(pred[-1], 0.0) / -slope), 1)}


def gather_evidence(ad: AssetData, code: str) -> tuple[list[Evidence], dict]:
    sp = ad.spec(code)
    health = assess(ad, code)
    if "residual_z_30d" not in health:
        raise ValueError(f"not enough data on {code} for a root cause analysis")
    q = health["quality"]
    z = health["residual_z_30d"]
    anomalous = abs(z) >= WATCH_SIGMAS or health["residual_trend"]["significant"]
    loads = ", ".join(_load_names(ad, code)) or "the loads"
    ev: list[Evidence] = []

    # 1. Is the behaviour explained by the loads?
    attribution = _attribution(ad, code)
    structural = [h for h in STRUCTURAL_BY_KIND.get(own_kind(ad, code), ())]
    if not anomalous:
        ev.append(Evidence("load_explained",
                           f"Readings match the load-based expectation (residual {z:+.1f} sigma); "
                           f"{100 * (1 - attribution['unexplained_share']):.0f}% of the recent "
                           f"change is explained by {loads}.",
                           {"normal_load_response": 4.0, "instrument_drift": -1.0,
                            **{h: -2.0 for h in structural}}, attribution))
    else:
        ev.append(Evidence("unexplained_change",
                           f"The loads ({loads}) do not explain the recent behaviour: residual "
                           f"{z:+.1f} sigma, {100 * attribution['unexplained_share']:.0f}% of "
                           f"the recent change unexplained.",
                           {"normal_load_response": -4.0}, attribution))

    # 2. Instrument and telemetry checks.
    if q.get("flatline"):
        ev.append(Evidence("flatline", f"Value frozen at {q['flatline']['value']} for "
                           f"{q['flatline']['hours']} h since {q['flatline']['since']}.",
                           {"stuck_sensor": 5.0, "normal_load_response": -1.0}, q["flatline"]))
    if q.get("spikes"):
        ev.append(Evidence("spikes", f"{len(q['spikes'])} isolated spike(s) that return to the "
                           f"previous level immediately.",
                           {"telemetry_spikes": 3.0 + (1.0 if not anomalous else 0.0),
                            "normal_load_response": -1.0},
                           {"spikes": q["spikes"]}))
    onset = _onset(ad, code) if anomalous else None
    if q.get("step"):
        ev.append(Evidence("abrupt_step", f"Abrupt permanent step of {q['step']['size']:+} "
                           f"{sp.unit} at {q['step']['timestamp']} (one reading to the next).",
                           {"calibration_offset": 3.0, "drain_blockage": -1.0,
                            "instrument_drift": -1.0, "progressive_slope_failure": -1.0},
                           q["step"]))
    elif anomalous and onset:
        ev.append(Evidence("gradual_onset", f"Gradual departure starting around {onset[:10]} "
                           f"(changepoint in the residual), no abrupt step.",
                           {"calibration_offset": -2.0, "stuck_sensor": -1.0},
                           {"onset": onset}))
    ev += _known_change_evidence(ad, code, structural)

    # 3. Spatial corroboration by neighbouring instruments.
    neighbours = _neighbour_states(ad, code)
    same_sign = [n for n in neighbours if n["residual_z_30d"] is not None
                 and n["kind"] == own_kind(ad, code) and abs(n["residual_z_30d"]) >= WATCH_SIGMAS
                 and np.sign(n["residual_z_30d"]) == np.sign(z) and not n["step"]]
    if anomalous or q.get("step"):  # a step is judged by its neighbours even when small
        if q.get("step"):
            step_day = pd.Timestamp(q["step"]["timestamp"])
            stepped_together = [n for n in neighbours if n["step"] and abs(
                pd.Timestamp(n["step"]["timestamp"]) - step_day) <= pd.Timedelta(days=2)]
            if stepped_together:
                ev.append(Evidence("neighbour_step", "Neighbouring instruments stepped at the "
                                   "same time, pointing to a real event, not one instrument.",
                                   {"calibration_offset": -3.0},
                                   {"neighbours": [n["code"] for n in stepped_together]}))
            else:
                ev.append(Evidence("isolated_step", "No neighbouring instrument shows a step at "
                                   "that time: the change is confined to this instrument.",
                                   {"calibration_offset": 2.0}, {}))
        elif same_sign:
            ev.append(Evidence("neighbour_corroboration",
                               f"{len(same_sign)} neighbouring {own_kind(ad, code)}(s) show "
                               f"the same unexplained change: "
                               + ", ".join(f"{n['code']} ({n['residual_z_30d']:+.1f} sigma)"
                                           for n in same_sign) + ".",
                               {"instrument_drift": -2.0, **{h: 1.0 for h in structural}},
                               {"neighbours": same_sign}))
        elif not q.get("flatline"):
            ev.append(Evidence("no_corroboration", "No neighbouring instrument of the same type "
                               "shows a similar change.",
                               {"instrument_drift": 1.5}, {}))

    # 3a. Design alert level exceeded although the load model explains the reading: the loads
    # themselves (typically construction) have pushed the instrument beyond its design level.
    if health.get("alert_exceeded") and not anomalous and not q.get("flatline"):
        ev.append(_alert_attribution(ad, code, sp, health))

    # 3b. A large anomaly in recent months that has since recovered (not anomalous now).
    episode = _recent_episode(ad, code) if not anomalous else None
    if episode and not q.get("flatline"):
        ev.append(Evidence("recovered_episode",
                           f"Between {episode['start'][:10]} and {episode['end'][:10]} the "
                           f"reading departed from expectation by {episode['peak_z']:+.1f} sigma "
                           f"for {episode['days']} days and has since recovered.",
                           {"normal_load_response": -3.0, "instrument_drift": -1.0}, episode))
        ev += _episode_signatures(ad, code, episode)

    # 4. Physical signatures between related instrument types and drivers.
    if anomalous and not q.get("flatline"):
        ev += _physical_signatures(ad, code, z, neighbours, stepped=bool(q.get("step")))
    # 5. Design signal (v0.6 Phase 2): the TARP level is reported as context only. Its weights
    # are empty, so it changes no hypothesis score in this phase.
    ev += _design_tarp_evidence(ad, code, sp.unit)
    context = {"health": health, "attribution": attribution, "onset": onset,
               "neighbours": neighbours}
    return ev, context


def _design_tarp_evidence(ad: AssetData, code: str, unit: str) -> list[Evidence]:
    """"Design TARP Amber since ..." when the instrument has a TARP plan (no score weights)."""
    if not tarp.plan_of(ad, code):
        return []
    status = tarp.tarp_status(ad, code)
    line = tarp.evidence_line(status, unit)
    if not line:
        return []
    return [Evidence("design_tarp", line, {},
                     {"level": status["level"], "since": status["since"],
                      "crossings": len(status["crossings"])})]


EVIDENCE_ONLY = {"known_instrument_change"}
KNOWN_CHANGE_DAYS = 180     # recorded instrument changes this recent are examined


def _known_change_evidence(ad: AssetData, code: str, structural: list[str]) -> list[Evidence]:
    """v0.6 reduction layer: a recorded probe swap or new calibration certificate in the recent
    record. A step at that instant is the instrument change, not the structure (the evidence
    names the certificate or probe). If only the stored (raw) readings step there and the
    reduced series does not, the reduction absorbed the change, which is said as well."""
    changes = getattr(ad, "known_changes", None)
    marks = changes(code) if changes else []
    if not marks:
        return []
    df = ad.get_series(code)
    if df.empty:
        return []
    end = df["timestamp"].iloc[-1]
    raw = ad.raw_frame(code) if hasattr(ad, "raw_frame") else df
    out = []
    for m in marks:
        t = pd.Timestamp(m["timestamp"])
        if t < end - pd.Timedelta(days=KNOWN_CHANGE_DAYS) or t > end:
            continue
        label = str(m.get("label") or m.get("description") or m.get("kind"))
        data = {"timestamp": t.isoformat(), "kind": str(m.get("kind", "change")), "label": label}
        step = step_at(df, t)
        if step:
            out.append(Evidence("known_instrument_change",
                                f"The readings step by {step['size']:+} {ad.spec(code).unit} at "
                                f"the recorded instrument change on {t.date()} ({label}): the "
                                f"instrument change, not a structural signal.",
                                {"known_instrument_change": 8.0, "calibration_offset": -3.0,
                                 "instrument_drift": -1.0, **{h: -2.0 for h in structural}},
                                {**data, "step": step}))
            continue
        raw_step = step_at(raw, t) if raw is not df else None
        if raw_step:
            out.append(Evidence("known_instrument_change",
                                f"The stored readings step by {raw_step['size']:+} "
                                f"{ad.spec(code).unit} at the recorded instrument change on "
                                f"{t.date()} ({label}); the reduction with the calibration "
                                f"valid after it removes the step.",
                                {"known_instrument_change": 6.0, "normal_load_response": -2.0,
                                 "calibration_offset": -2.0},
                                {**data, "raw_step": raw_step}))
    return out


LOAD_GROUP_CAUSE = {"excavation": "excavation_induced_movement",
                    "hydrostatic": "pore_pressure_driven_movement",
                    "traffic": "subgrade_settlement"}


def _alert_attribution(ad: AssetData, code: str, sp, health: dict) -> Evidence:
    """Which load group carried the instrument past its alert level (change over the record)."""
    f = get_baseline(ad, code).frame
    head, tail = f.head(30), f.tail(30)
    parts = {c.removeprefix("contribution_"): float(tail[c].mean() - head[c].mean())
             for c in f.columns if c.startswith("contribution_")}
    total = sum(abs(v) for v in parts.values()) or 1.0
    group, change = max(parts.items(), key=lambda kv: abs(kv[1])) if parts else ("", 0.0)
    cause = LOAD_GROUP_CAUSE.get(group)
    applicable = cause in hypotheses_for(ad.asset_type) and own_kind(ad, code) in DEFORMATION_KINDS
    weights = {"normal_load_response": -3.0, "instrument_drift": -1.0}
    if applicable and abs(change) / total >= 0.5:
        weights[cause] = 5.0
    return Evidence("alert_level_exceeded",
                    f"Latest reading {health['latest']} {sp.unit} is beyond the design alert "
                    f"level {sp.alert_level} {sp.unit}; the load model attributes "
                    f"{100 * abs(change) / total:.0f}% of the change over the record to "
                    f"{group or 'no load'}.", weights,
                    {"parts": {k: round(v, 3) for k, v in parts.items()}})


EPISODE_SIGMAS = 5.0
EPISODE_MIN_DAYS = 7
EPISODE_LOOKBACK_DAYS = 240


def _recent_episode(ad: AssetData, code: str) -> dict | None:
    """Longest run (>= 7 days) of |residual z| >= 5 in the last 240 days, if any."""
    z = get_baseline(ad, code).residual_z().tail(EPISODE_LOOKBACK_DAYS)
    big = (z.abs() >= EPISODE_SIGMAS).to_numpy()
    best, start = None, None
    for i, flag in enumerate(np.append(big, False)):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            if i - start >= EPISODE_MIN_DAYS and (best is None or i - start > best[1] - best[0]):
                best = (start, i)
            start = None
    if best is None:
        return None
    seg = z.iloc[best[0]:best[1]]
    peak = float(seg.iloc[int(np.argmax(seg.abs().to_numpy()))])
    return {"start": seg.index[0].isoformat(), "end": seg.index[-1].isoformat(),
            "days": int(len(seg)), "peak_z": round(peak, 1)}


def _episode_signatures(ad: AssetData, code: str, episode: dict) -> list[Evidence]:
    kind = own_kind(ad, code)
    out: list[Evidence] = []
    if kind in PIEZOMETRIC_KINDS and episode["peak_z"] > 0 and "excavation" in ad.driver_sensors:
        ex = ad.driver_series("excavation", "D").dropna()
        t0, t1 = pd.Timestamp(episode["start"]), pd.Timestamp(episode["end"])
        window = ex.loc[t0 - pd.Timedelta(days=30): t1]
        # the residual already removes what the regional level explains
        if len(window) > 1 and float(window.iloc[-1] - window.iloc[0]) > 0:
            out.append(Evidence("groundwater_recovered_during_excavation",
                                "Groundwater rose above expectation during active excavation "
                                "while the regional level stayed put, then fell back: the "
                                "dewatering stopped working for a while.",
                                {"dewatering_failure": 5.0, "drain_blockage": -1.0}, episode))
    return out


def _load_names(ad: AssetData, code: str) -> list[str]:
    names = {"water_level": "water level", "rainfall": "rain", "temperature": "season",
             "excavation": "excavation", "traffic": "traffic"}
    return [names[d] for d in ad.drivers_of(code)]


def _physical_signatures(ad: AssetData, code: str, z: float, neighbours: list[dict],
                         stepped: bool = False) -> list[Evidence]:
    kind = own_kind(ad, code)
    by_kind: dict[str, list[dict]] = {}
    for n in neighbours:
        if n["residual_z_30d"] is not None and not n["step"] and "flatline" not in \
                n["quality_issues"]:
            by_kind.setdefault(n["kind"], []).append(n)
    out: list[Evidence] = []

    def strongest(kinds: set[str]) -> dict | None:
        cands = [n for k in kinds for n in by_kind.get(k, [])]
        return max(cands, key=lambda n: abs(n["residual_z_30d"])) if cands else None

    me = ad.spec(code)

    def nearest(kinds: set[str], same_zone_only: bool = False) -> dict | None:
        """Same-zone instrument first, then the closest one (a weir collects the seepage of
        its own section, not of the whole asset)."""
        cands = [n for k in kinds for n in by_kind.get(k, [])]
        if same_zone_only:
            cands = [n for n in cands if me.zone and ad.spec(n["code"]).zone == me.zone]
        if not cands:
            return None
        return min(cands, key=lambda n: (ad.spec(n["code"]).zone != me.zone or not me.zone,
                                          float(np.linalg.norm(np.subtract(
                                              me.position, ad.spec(n["code"]).position)))))

    # ---- seepage vs pore pressure (dams, lake embankments)
    if kind in PIEZOMETRIC_KINDS and z > 0:
        weir = nearest(SEEPAGE_KINDS)
        if weir and weir["residual_z_30d"] <= -WATCH_SIGMAS:
            out.append(Evidence("pressure_up_seepage_down",
                                f"Pore pressure rising while seepage at {weir['code']} is "
                                f"falling ({weir['residual_z_30d']:+.1f} sigma): water is being "
                                f"held back instead of drained.",
                                {"drain_blockage": 4.0, "internal_erosion": -3.0}, weir))
        elif weir and weir["residual_z_30d"] >= WATCH_SIGMAS:
            out.append(Evidence("pressure_up_seepage_up",
                                f"Pore pressure and seepage at {weir['code']} both rising "
                                f"({weir['residual_z_30d']:+.1f} sigma): a new or enlarged "
                                f"seepage path.", {"internal_erosion": 4.0, "drain_blockage": -2.0},
                                weir))
    if kind in SEEPAGE_KINDS:
        pz = strongest(PIEZOMETRIC_KINDS)
        if pz and z <= -WATCH_SIGMAS and pz["residual_z_30d"] >= WATCH_SIGMAS:
            out.append(Evidence("seepage_down_pressure_up",
                                f"Seepage falling while pore pressure at {pz['code']} rises "
                                f"({pz['residual_z_30d']:+.1f} sigma).",
                                {"drain_blockage": 4.0, "internal_erosion": -3.0}, pz))
        elif pz and z >= WATCH_SIGMAS and pz["residual_z_30d"] >= WATCH_SIGMAS:
            out.append(Evidence("seepage_up_pressure_up",
                                f"Seepage and pore pressure at {pz['code']} both rising.",
                                {"internal_erosion": 4.0}, pz))

    # ---- wetting with rising seepage in the same zone (internal erosion precursor, R7)
    if kind == "soil_moisture" and z >= WATCH_SIGMAS:
        weir = nearest(SEEPAGE_KINDS, same_zone_only=True)
        if weir and weir["residual_z_30d"] >= WATCH_SIGMAS:
            out.append(Evidence("wetting_with_seepage_up",
                                f"Soil moisture {z:+.1f} sigma above expectation while seepage at "
                                f"{weir['code']} in the same zone rises "
                                f"({weir['residual_z_30d']:+.1f} sigma): water is finding a new "
                                f"path through the fill.",
                                {"internal_erosion": 4.0, "instrument_drift": -2.0}, weir))

    # ---- groundwater falling locally while the ground settles (metro, airport)
    if kind in PIEZOMETRIC_KINDS and z <= -WATCH_SIGMAS:
        st = [n for k in SETTLEMENT_KINDS for n in by_kind.get(k, [])
              if abs(n["residual_z_30d"]) >= WATCH_SIGMAS]
        if st:
            out.append(Evidence("drawdown_with_settlement",
                                f"Groundwater {z:+.1f} sigma below expectation while "
                                f"{st[0]['code']} moves {st[0]['residual_z_30d']:+.1f} sigma: "
                                f"local drawdown consolidating the ground.",
                                {"groundwater_drawdown_settlement": 4.0,
                                 "instrument_drift": -2.0}, st[0]))
    # ---- excess pore pressure under traffic with settling pavement (airports)
    if kind in PIEZOMETRIC_KINDS and z >= WATCH_SIGMAS and "traffic" in ad.driver_sensors:
        st = [n for k in SETTLEMENT_KINDS for n in by_kind.get(k, [])
              if n["residual_z_30d"] <= -WATCH_SIGMAS]
        if st:
            out.append(Evidence("pressure_with_pavement_settlement",
                                f"Excess pore pressure ({z:+.1f} sigma) builds under traffic "
                                f"while {st[0]['code']} settles {st[0]['residual_z_30d']:+.1f} "
                                f"sigma: the subgrade is softening.",
                                {"subgrade_settlement": 4.0, "instrument_drift": -2.0,
                                 "drain_blockage": -1.0}, st[0]))
    # ---- groundwater recovering while excavation continues (mines, metro stations)
    if kind in PIEZOMETRIC_KINDS and z > 0 and "excavation" in ad.driver_sensors:
        ex = ad.driver_series("excavation", "D").dropna()
        advance = float(ex.iloc[-1] - ex.iloc[-31]) if len(ex) > 31 else 0.0
        if advance > 0:
            out.append(Evidence("groundwater_recovering",
                                f"Groundwater / pore pressure {z:+.1f} sigma above expectation "
                                f"while excavation advanced {advance:.1f} m in the last 30 days: "
                                f"the dewatering is not keeping the ground drained.",
                                {"dewatering_failure": 4.0, "drain_blockage": -1.0,
                                 "instrument_drift": -1.0}, {"excavation_advance_30d": advance}))

    if kind in DEFORMATION_KINDS:
        # ---- movement with rising pore pressure (embankment / pit slopes)
        pz = strongest(PIEZOMETRIC_KINDS)
        if pz and pz["residual_z_30d"] >= WATCH_SIGMAS and abs(z) >= WATCH_SIGMAS:
            out.append(Evidence("movement_with_pressure",
                                f"Displacement departing from expectation while pore pressure "
                                f"at {pz['code']} is {pz['residual_z_30d']:+.1f} sigma above "
                                f"expectation: reduced effective stress.",
                                {"pore_pressure_driven_movement": 4.0, "dewatering_failure": 1.0,
                                 "instrument_drift": -2.0}, pz))
        # ---- groundwater falling with settlement (metro, airport)
        if kind in SETTLEMENT_KINDS:
            gw = [n for n in by_kind.get("standpipe", []) + by_kind.get("piezometer", [])
                  if n["residual_z_30d"] <= -WATCH_SIGMAS]
            if gw:
                out.append(Evidence("settlement_with_drawdown",
                                    f"Settlement departs from expectation while groundwater at "
                                    f"{gw[0]['code']} is {gw[0]['residual_z_30d']:+.1f} sigma "
                                    f"below expectation (local drawdown the regional level does "
                                    f"not explain).",
                                    {"groundwater_drawdown_settlement": 4.0,
                                     "subgrade_settlement": -1.0, "instrument_drift": -1.0},
                                    {"groundwater": [n["code"] for n in gw]}))
        # ---- settlement with excess pore pressure under traffic (pavements)
        if kind in SETTLEMENT_KINDS and "traffic" in ad.driver_sensors:
            pz = [n for n in by_kind.get("piezometer", []) + by_kind.get("standpipe", [])
                  if n["residual_z_30d"] >= WATCH_SIGMAS]
            if pz and z <= -WATCH_SIGMAS:
                out.append(Evidence("settlement_with_excess_pressure",
                                    f"Settlement {z:+.1f} sigma beyond expectation while excess "
                                    f"pore pressure builds at {pz[0]['code']} "
                                    f"({pz[0]['residual_z_30d']:+.1f} sigma): the subgrade is "
                                    f"softening under traffic.",
                                    {"subgrade_settlement": 4.0,
                                     "groundwater_drawdown_settlement": -2.0,
                                     "instrument_drift": -1.0}, pz[0]))
        # ---- movement tracking excavation progress
        if "excavation" in ad.driver_sensors:
            res = _recent_residual(ad, code, 120)
            ex = ad.driver_series("excavation", "D").reindex(res.index)
            c = _corr(res, ex)
            if c is not None and abs(c) >= 0.7 and float(ex.max() - ex.min()) > 0:
                out.append(Evidence("movement_tracks_excavation",
                                    f"The unexplained movement grows with excavation progress "
                                    f"(correlation {c:+.2f} over 120 days).",
                                    {"excavation_induced_movement": 3.0,
                                     "instrument_drift": -1.5}, {"corr": round(c, 3)}))
        # ---- accelerating rate (failure precursor)
        # (a step inside the window would look like a burst of rate: not a trend)
        acc = None if stepped else _acceleration(ad, code)
        if acc and acc["same_direction"] and acc["ratio"] >= 2.0 and acc["late_vs_early"] >= 1.2:
            weights = {"progressive_slope_failure": 4.0 if kind in SLOPE_KINDS else 1.0,
                       "instrument_drift": -1.5, "excavation_induced_movement": -1.0}
            out.append(Evidence("accelerating_movement",
                                f"Movement rate {acc['rate_recent_per_day']:+.3f}/day over the "
                                f"last 30 days, {acc['ratio']:.1f}x the rate before, and still "
                                f"increasing.", weights, acc))
        # ---- inverse velocity (excavated slopes; R10)
        # Fukuzono / Voight: 1/velocity falling linearly towards zero is the signature of
        # tertiary creep before a slope failure, not of a pore-pressure response.
        inv = None if stepped else _inverse_velocity(ad, code)
        if inv and abs(z) >= WATCH_SIGMAS and kind in SLOPE_KINDS \
                and "excavation" in ad.driver_sensors:
            out.append(Evidence("inverse_velocity_trend",
                                f"Inverse velocity falls linearly (R2 {inv['r2']:.2f}); "
                                f"extrapolated to zero in about {inv['days_to_zero']:.0f} days.",
                                {"progressive_slope_failure": 2.0,
                                 "pore_pressure_driven_movement": -1.0}, inv))
        # ---- settlement with traffic and wet periods (pavements)
        if kind in SETTLEMENT_KINDS and "traffic" in ad.driver_sensors:
            res = _recent_residual(ad, code, 180)
            tr = ad.driver_series("traffic", "D").reindex(res.index)
            c_tr = _corr(res.diff(), tr)
            c_cum = _corr(res, tr.cumsum())
            c_wet = None
            if "rainfall" in ad.driver_sensors:
                rain = ad.driver_series("rainfall", "D").reindex(res.index).fillna(0.0)
                c_wet = _corr(res.diff(), rain.ewm(span=14).mean())
            strong = [v for v in (c_cum, c_tr, c_wet) if v is not None and abs(v) >= 0.3]
            if c_cum is not None and abs(c_cum) >= 0.7 and strong:
                out.append(Evidence("settlement_with_traffic",
                                    f"The unexplained settlement accumulates with traffic "
                                    f"(correlation with cumulative traffic {c_cum:+.2f}"
                                    + (f", with wet periods {c_wet:+.2f}" if c_wet is not None
                                       else "") + ").",
                                    {"subgrade_settlement": 3.0 + (1.0 if c_wet is not None and
                                                                   abs(c_wet) >= 0.3 else 0.0),
                                     "instrument_drift": -1.5},
                                    {"corr_cum_traffic": c_cum, "corr_traffic": c_tr,
                                     "corr_wet": c_wet}))
    return out


# --------------------------------------------------------------------------- scoring
def score(evidence: list[Evidence], asset_type: str = "dam") -> list[dict]:
    allowed = hypotheses_for(asset_type)
    # a hypothesis only some evidence can raise (v0.6 known_instrument_change) is ranked only
    # when evidence names it, so it never wins a tie at zero and pre-v0.6 rankings are unchanged
    named = {h for e in evidence for h in e.weights}
    allowed = [h for h in allowed if h not in EVIDENCE_ONLY or h in named]
    totals = {h: 0.0 for h in allowed}
    support: dict[str, list[str]] = {h: [] for h in allowed}
    against: dict[str, list[str]] = {h: [] for h in allowed}
    for e in evidence:
        for h, w in e.weights.items():
            if h not in totals:
                continue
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


def analyze_root_cause(ad: AssetData, code: str) -> dict:
    """Full RCA for one instrument: evidence, ranked hypotheses and a one-line summary."""
    if ad.spec(code).role == "driver":
        raise ValueError(f"{code} measures a driver; RCA applies to response instruments")
    return ad.memo(("rca", code), lambda: _analyze(ad, code))


def _analyze(ad: AssetData, code: str) -> dict:
    evidence, ctx = gather_evidence(ad, code)
    ranked = score(evidence, ad.asset_type)
    top = ranked[0]
    summary = (f"{code} is {ctx['health']['status']}. Most likely cause: {top['title']} "
               f"(support {top['support']:.0%} of the evidence score).")
    return {"code": code, "sensor_id": code, "status": ctx["health"]["status"],
            "summary": summary, "most_likely": top["hypothesis"], "hypotheses": ranked,
            "evidence": [{"name": e.name, "finding": e.finding, "weights": e.weights}
                         for e in evidence],
            "attribution": ctx["attribution"], "onset": ctx["onset"],
            "neighbours": [{k: n[k] for k in ("code", "kind", "status", "residual_z_30d")}
                           for n in ctx["neighbours"]],
            "runbook_query": HYPOTHESES[top["hypothesis"]].runbook_query}
