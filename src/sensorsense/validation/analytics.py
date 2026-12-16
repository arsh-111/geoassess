"""Validate the analytics on every asset type against the scenario ground truth and write a
markdown report (eval/analytics_report.md).

    PYTHONPATH=src python -m sensorsense.validation                 # all types, all seeds
    PYTHONPATH=src python -m sensorsense.validation --quick         # dev seed only, fewer pairs
    PYTHONPATH=src python -m sensorsense.validation --types dam mine
    PYTHONPATH=src python -m sensorsense.validation --jobs 1        # no worker processes

Assets come from ``sensorsense.scenario.registry`` (``get_template(t).generate``); the
analytics run on an ``AssetData`` built straight from the generated asset (no database).
Seed 7 is the development seed (rules were tuned while looking at it); the other seeds replay
the same incidents with different weather and noise and were only evaluated.

Per asset type the report gives:
    lag accuracy    estimated vs true lag (``GeneratedAsset.true_lag_hours``), tolerance one
                    analysis step or 25 %; abstentions (methods disagree) counted separately
    RCA accuracy    top hypothesis vs the injected ground truth for every response instrument
    false alarms    unaffected instruments not reported OK
    lag confidence  consensus confidence grade and whether the truth lies in the bootstrap
                    consensus interval (widened by the scoring tolerance)
    hysteresis      index consensus and its phase lag vs the true lag (unaffected instruments)
    forecast        QRA + conformal on held-out data: coverage of the 90 % interval, pinball,
                    Winkler, CRPS, PIT flatness (largest bin deviation from 0.10); and the
                    previous CQR + adaptive coverage for comparison (full run only)
    early warning   behaviour warnings vs structural ground-truth events: detected, delay after
                    the first sensor onset (``sensor_onsets``), lead time vs the first
                    health-check ALERT on an affected instrument (alert replay), false warnings
    design TARP     (v0.6 Phase 2) TARP crossings of the noisy readings vs the scenario's
                    ``tarp_truth`` (crossings of the noise-free signal): time error, pass within
                    +-1 day, spurious crossings per sensor-year, crossings during the 180 mm
                    storm, and the same with every persistence set to 0 h. The plans come from
                    the scenario; nothing is tuned.
Asset types run in parallel worker processes (``--jobs``); results do not depend on it.
"""

from __future__ import annotations

import argparse
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from ..analytics import (
    alerts,
    behaviour,
    changepoint,
    conformal,
    explain,
    health,
    hysteresis,
    lag,
    qra,
    rca,
    tarp,
)
from ..analytics.accessor import AssetData
from ..contracts.catalog import ASSET_TYPES

DEV_SEED = 7
HELDOUT_SEEDS = (11, 23)
REPORT = Path(__file__).resolve().parents[3] / "eval" / "analytics_report.md"
MAX_LAG_PAIRS = 8          # per asset type (lag analysis is the slowest section)
QUICK_LAG_PAIRS = 5
CQR_SENSORS = 2            # per asset type
HYSTERESIS_SENSORS = 4
MATCH_DAYS = 90           # a finding started up to this long after an event onset can explain it


def generate(asset_type: str, seed: int) -> tuple[AssetData, object]:
    from ..scenario.registry import get_template

    gen = get_template(asset_type).generate(name=f"validation {asset_type}", origin=None,
                                            seed=seed)
    return AssetData.from_generated(gen, f"{asset_type}-{seed}"), gen


def _table(header: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header),
            *["| " + " | ".join(str(c) for c in r) + " |" for r in rows]]


def expected_causes(ad: AssetData) -> dict[str, str]:
    return {c: h for e in ad.events for c, h in e.expected_cause.items()}


# --------------------------------------------------------------------------- sections
def lag_eval(ad: AssetData, gen, max_pairs: int = MAX_LAG_PAIRS) -> dict:
    affected = set(expected_causes(ad))
    pairs = [(c, d) for (c, d) in sorted(gen.true_lag_hours)
             if ad.has(c) and d in ad.driver_sensors and c not in affected]
    rows, correct, abstained, wrong, in_ci, with_ci = [], 0, 0, 0, 0, 0
    grades: dict[str, list[int]] = {}
    for code, drv in pairs[:max_pairs]:
        truth = gen.true_lag_hours[(code, drv)]
        step = lag.SETTINGS[drv].step_hours
        try:
            res = lag.analyze_lag(ad, code, drv)
        except ValueError as exc:
            rows.append([code, drv, f"{truth:.0f}", "-", "-", "-", "-", f"error: {exc}"])
            continue
        est = res["lag_hours"]
        tol = max(step, 0.25 * truth)
        ok = est is not None and abs(est - truth) <= tol
        if est is None:
            verdict, abstained = "abstained", abstained + 1
        elif ok:
            verdict, correct = "correct", correct + 1
        else:
            verdict, wrong = "WRONG", wrong + 1
        ci = res.get("consensus_ci_hours")
        if ci is not None:
            with_ci += 1
            inside = ci[0] - tol <= truth <= ci[1] + tol
            in_ci += inside
        conf = res.get("confidence") or "none"
        if est is not None:
            grades.setdefault(conf, [0, 0])
            grades[conf][0] += ok
            grades[conf][1] += 1
        rows.append([code, drv, f"{truth:.0f}", "-" if est is None else f"{est:.0f}",
                     res["agreement"], conf,
                     "-" if ci is None else f"{ci[0]:.0f}-{ci[1]:.0f}", verdict])
    return {"rows": rows, "correct": correct, "abstained": abstained, "wrong": wrong,
            "scored": len(rows), "in_ci": in_ci, "with_ci": with_ci, "grades": grades}


def hysteresis_eval(ad: AssetData, gen) -> list[list]:
    """Index consensus for unaffected instruments with a known lag to a load driver."""
    affected = set(expected_causes(ad))
    rows = []
    for (code, drv) in sorted(gen.true_lag_hours):
        if len(rows) >= HYSTERESIS_SENSORS:
            break
        if not ad.has(code) or code in affected or drv not in hysteresis.LOAD_DRIVERS \
                or drv not in ad.driver_sensors or drv == "rainfall":
            continue
        r = hysteresis.analyze_hysteresis(ad, code, drv)
        c, ix = r.get("consensus") or {}, r.get("indices") or {}
        if not c:
            continue
        rows.append([code, drv, r["n_cycles"], ix.get("lloyd_hi"), ix.get("zuecco_ratio"),
                     ix.get("normalized_area"), c["hysteretic"], c["direction"],
                     c["phase_lag_hours"], f"{gen.true_lag_hours[(code, drv)]:.0f}"])
    return rows


def forecast_eval(ad: AssetData, with_cqr: bool) -> list[list]:
    rows = []
    affected = set(expected_causes(ad))
    codes = [c for c in ad.list_codes(include_drivers=False) if c not in affected]
    for code in codes[:CQR_SENSORS]:
        pipe = qra.fit_pipeline(ad, code)
        ev = pipe["evaluation"]
        dev = max(abs(v - 0.1) for v in ev["pit_histogram"])
        cqr = conformal.evaluate_cqr(ad, code)["cqr_adaptive"]["coverage"] if with_cqr else "-"
        rows.append([code, ev["coverage"], ev["raw_qra_coverage"], ev["pinball_loss"],
                     ev["winkler_score"], ev["crps"], round(dev, 3), cqr])
    return rows


def rca_eval(ad: AssetData) -> dict:
    """RCA top hypothesis vs ground truth. ``hits`` / ``n`` / ``misses`` / ``false_alarms``
    cover the pre-v0.6 instruments only, so the numbers stay comparable with earlier reports;
    the v0.6 reduction-layer instruments (``V06_KINDS``) are reported separately in ``new``."""
    truth = expected_causes(ad)
    out = {"hits": 0, "n": 0, "misses": [], "false_alarms": [],
           "new": {"hits": 0, "n": 0, "misses": [], "false_alarms": [], "rows": []}}
    for code in ad.list_codes(include_drivers=False):
        exp = truth.get(code, "normal_load_response")
        try:
            got = rca.analyze_root_cause(ad, code)["most_likely"]
        except ValueError:
            got = "n/a"
        bucket = out["new"] if ad.spec(code).kind in V06_KINDS else out
        bucket["n"] += 1
        bucket["hits"] += got == exp
        if got != exp:
            bucket["misses"].append(f"{code}: {got} (expected {exp})")
        status = health.assess(ad, code)["status"]
        if code not in truth and status != "OK":
            bucket["false_alarms"].append(code)
        if bucket is out["new"]:
            bucket["rows"].append([code, ad.spec(code).kind, exp, got,
                                   "yes" if got == exp else "no", status])
    return out


V06_KINDS = {"inclinometer_profile", "vw_piezometer", "barometer"}


def _has_reduction(gen) -> bool:
    return bool(getattr(gen, "profile_surveys", None) or getattr(gen, "raw_units", None))


def _profile_errors(full: dict, truth: dict) -> dict:
    """Cumulative-profile error vs the true profiles (mm): RMS and max over every survey and
    depth (A and B), and the top-of-casing resultant error on the latest survey."""
    true = {pd.Timestamp(t["timestamp"]): t for t in truth.get("true_profiles", [])}
    diffs, top = [], None
    for sv in full["all_surveys"]:
        t = true.get(pd.Timestamp(sv["timestamp"]))
        if t is None:
            continue
        da = np.asarray(sv["cumulative_a"]) - np.asarray(t["cumulative_a_mm"])
        db = np.asarray(sv["cumulative_b"]) - np.asarray(t["cumulative_b_mm"])
        diffs.append(np.concatenate([da, db]))
        top = float(np.hypot(sv["cumulative_a"][0], sv["cumulative_b"][0])
                    - np.hypot(t["cumulative_a_mm"][0], t["cumulative_b_mm"][0]))
    if not diffs:
        return {"rms": None, "max": None, "top": None}
    d = np.concatenate(diffs)
    return {"rms": float(np.sqrt(np.mean(d * d))), "max": float(np.max(np.abs(d))),
            "top": top}


def _replay_days(ad: AssetData, code: str, since: pd.Timestamp | None = None) -> dict:
    st = alerts.daily_status(ad, code)
    if st.empty:
        return {"watch": 0, "alert": 0, "days": 0}
    lv = st["level"]
    if since is not None:
        lv = lv[lv.index >= since]
    return {"watch": int((lv == 1).sum()), "alert": int((lv >= 2).sum()), "days": int(len(lv))}


def reduction_eval(ad: AssetData, gen) -> dict:
    """v0.6 reduction layer vs ``GeneratedAsset.reduction_truth``.

    profile        shear-zone depth error (pass = within one probe interval); cumulative
                   profile error with all corrections, without bias-shift, without rotation and
                   without either; estimated rotation and bias shifts vs the injected faults
    vibrating wire error of the reduced pressure vs the true pressure with and without
                   barometric compensation and of the logger's stored values; health status,
                   unexplained trend and alert-replay WATCH/ALERT days on each variant
    known change   RCA on the VW instrument as reduced, and on the stored logger series (which
                   steps at the swap) with the recorded change known: the step must be
                   attributed to ``known_instrument_change``
    """
    from dataclasses import replace

    from ..reduction import inclinometer

    out: dict = {"profiles": [], "vw": [], "attribution": []}
    truth_all = getattr(gen, "reduction_truth", {}) or {}
    for code, surveys in (getattr(gen, "profile_surveys", {}) or {}).items():
        truth = truth_all.get(code, {})
        variants = {"all corrections": {}, "no bias-shift": {"correct_bias": False},
                    "no rotation": {"correct_rotation": False},
                    "none": {"correct_bias": False, "correct_rotation": False}}
        errs = {}
        full = None
        for name, kw in variants.items():
            f = inclinometer.reduce_profile_full(code, surveys, **kw)
            errs[name] = _profile_errors(f, truth)
            full = f if name == "all corrections" else full
        zone = full["profile"]["shear_zone"]
        interval = full["profile"]["interval_m"]
        true_depth = truth.get("shear_zone_depth_m")
        err = None if zone is None or true_depth is None else zone["depth_m"] - true_depth
        rot_from = truth.get("rotation_from")
        rot = next((sv["corrections"].get("rotation_deg") for sv in full["all_surveys"]
                    if rot_from is not None
                    and pd.Timestamp(sv["timestamp"]) == pd.Timestamp(rot_from)), None)
        bias = []
        for b in truth.get("bias_shift_surveys", []):
            sv = next((x for x in full["all_surveys"]
                       if pd.Timestamp(x["timestamp"]) == pd.Timestamp(b["timestamp"])), None)
            key = f"bias_shift_{str(b['axis']).lower()}"
            got = None if sv is None else sv["corrections"].get(key)
            bias.append((str(pd.Timestamp(b["timestamp"]).date()), b["axis"],
                         b["error_mm_per_interval"], got))
        out["profiles"].append({
            "code": code, "depth": None if zone is None else zone["depth_m"],
            "true_depth": true_depth, "error_m": err, "interval": interval,
            "pass": err is not None and abs(err) <= interval + 1e-9,
            "rate": None if zone is None else zone["rate_mm_per_day"],
            "errors": errs, "rotation": rot, "true_rotation": truth.get("rotation_deg"),
            "bias": bias})
    raw_units = getattr(gen, "raw_units", {}) or {}
    for code in raw_units:
        truth = truth_all.get(code, {})
        tp = truth.get("true_pressure")
        off_ad = AssetData.from_generated(gen, f"{ad.asset_id}-nobaro",
                                          reduction_options={code: {"vw": {"barometric":
                                                                           False}}})
        logger_ad = AssetData.from_generated(replace(gen, raw_units={
            c: v for c, v in raw_units.items() if c != code}), f"{ad.asset_id}-logger")
        logger_ad._known_changes[code] = list(ad.known_changes(code))   # recorded changes
        ref_end = None
        try:
            ref_end = health.get_baseline(ad, code).reference_end
        except ValueError:
            pass
        rows = []
        for name, a in (("compensated", ad), ("barometric OFF", off_ad),
                        ("stored logger values", logger_ad)):
            err = None
            if tp is not None:
                red = a.get_series(code).set_index("timestamp")["value"]
                t = tp.set_index("timestamp")["value"].reindex(red.index)
                d = (red - t).dropna()
                err = {"rmse": float(np.sqrt(np.mean(d * d))), "max": float(d.abs().max())}
            h = health.assess(a, code)
            trend = h.get("residual_trend") or {}
            rows.append({"variant": name, "err": err, "status": h["status"],
                         "z": h.get("residual_z_30d"), "sigma": h.get("residual_sigma"),
                         "trend": trend.get("change"), "trend_sig": trend.get("significant"),
                         "replay": _replay_days(a, code, ref_end)})
        out["vw"].append({"code": code, "rows": rows,
                          "barometer": ad.compensation_sensors.get("barometric_pressure")})
        for name, a in (("reduced (new certificate applied)", ad),
                        ("stored logger values (step at the swap)", logger_ad)):
            r = rca.analyze_root_cause(a, code)
            ev = [e for e in r["evidence"] if e["name"] == "known_instrument_change"]
            out["attribution"].append([code, name, r["most_likely"],
                                       "yes" if r["most_likely"] == "known_instrument_change"
                                       else "no", ev[0]["finding"] if ev else "-"])
    return out


def reduction_section(results: list[tuple[int, dict]]) -> list[str]:
    if not results:
        return []
    zrows, prow, brow, vrows, arows = [], [], [], [], []
    for seed, res in results:
        label = f"{seed} (dev)" if seed == DEV_SEED else f"{seed} (held out)"
        for p in res["profiles"]:
            zrows.append([label, p["code"], p["true_depth"], p["depth"],
                          "-" if p["error_m"] is None else f"{p['error_m']:+.2f}",
                          p["interval"], "PASS" if p["pass"] else "FAIL",
                          "-" if p["rate"] is None else f"{p['rate']:.4f}",
                          "-" if p["rotation"] is None else f"{p['rotation']:+.2f}",
                          p["true_rotation"]])
            for name, e in p["errors"].items():
                prow.append([label, p["code"], name,
                             "-" if e["rms"] is None else f"{e['rms']:.3f}",
                             "-" if e["max"] is None else f"{e['max']:.2f}",
                             "-" if e["top"] is None else f"{e['top']:+.2f}"])
            for date, axis, true_b, got in p["bias"]:
                brow.append([label, p["code"], date, axis, f"{true_b:+.4f}",
                             "not corrected" if got is None else f"{got:+.4f}"])
        for v in res["vw"]:
            for r in v["rows"]:
                e = r["err"] or {}
                rp = r["replay"]
                vrows.append([label, v["code"], r["variant"],
                              "-" if not e else f"{e['rmse']:.3f}",
                              "-" if not e else f"{e['max']:.2f}",
                              r["status"], r["z"], r["sigma"],
                              "-" if r["trend"] is None else
                              f"{r['trend']:+.2f}{' (significant)' if r['trend_sig'] else ''}",
                              f"{rp['watch']} / {rp['alert']} of {rp['days']}"])
        arows += [[label, *row] for row in res["attribution"]]
    return ["### Reduction layer (v0.6)", "",
            "Shear zone = depth of the peak incremental resultant on the latest survey; pass = "
            "within one probe interval of `reduction_truth`. Rotation = the probe-axis rotation "
            "estimated at the probe-change survey (correction applies the inverse).", "",
            *_table(["seed", "sensor", "true depth m", "estimated m", "error m", "interval m",
                     "+-1 interval", "rate mm/d", "rotation est. deg", "rotation true deg"],
                    zrows), "",
            "Cumulative profile error vs the true profiles (mm, every survey and depth, A and "
            "B), and the top-of-casing resultant error on the latest survey:", "",
            *_table(["seed", "sensor", "corrections", "RMS mm", "max mm", "top resultant mm"],
                    prow), "",
            "Bias-shift surveys: injected error vs the estimate subtracted (mm per interval):",
            "", *_table(["seed", "sensor", "survey", "axis", "true", "estimated"], brow), "",
            "Vibrating wire: reduced pressure vs the true pressure, and the health check on "
            "each variant (status, 30-day residual z, residual sigma, unexplained 90-day trend, "
            "alert-replay WATCH / ALERT days after the baseline reference). 'stored logger "
            "values' = the installation certificate only, no thermal / barometric terms.", "",
            *_table(["seed", "sensor", "variant", "RMSE kPa", "max kPa", "health", "z 30 d",
                     "sigma kPa", "trend 90 d", "replay WATCH / ALERT days"], vrows), "",
            "Known instrument change (probe / readout swap with a new certificate): RCA top "
            "hypothesis.", "",
            *_table(["seed", "sensor", "series analysed", "top hypothesis",
                     "known_instrument_change", "evidence"], arows), ""]


def _onset(e) -> pd.Timestamp:
    return min([e.start, *e.sensor_onsets.values()]) if e.sensor_onsets else e.start


def early_warning_eval(ad: AssetData, reference: str = "rolling", beh: dict | None = None
                       ) -> dict:
    """Behaviour early warnings vs ground truth (structural events only).

    detected      a warning raised at or after the event's first sensor onset that names at
                  least one affected instrument
    lead vs ALERT first health-check ALERT (alert replay) on an affected instrument after the
                  onset minus the first matching warning, in days (positive = earlier)
    lead vs onset warning time minus the first sensor onset (detection delay)
    false         warning *episodes* matching no structural event (wrong sensors, or raised
                  before onset); a WATCH and its MSPC-confirmed ALERT (same instruments) are
                  one episode
    unaffected    instruments named by the first matching warning that the event does not
                  affect
    mspc          share of post-reference days beyond the daily T2 / SPE limits (and EWMA)
    pre-onset     the same share on the days between the end of the first-year reference and
                  the first structural onset after it (an unaffected period by construction)
    ``reference`` selects the behaviour MSPC reference policy ("rolling" or "frozen").
    """
    beh = behaviour.assess(ad, reference=reference) if beh is None else beh
    events = [e for e in ad.events if e.category == "structural" and e.expected_cause]
    warnings = [(pd.Timestamp(w["raised_at"]).tz_convert(None), w) for w in beh["warnings"]]
    matched: set[str] = set()
    rows = []
    for e in events:
        onset = _onset(e)
        affected = set(e.expected_cause)
        hits = [(t, w) for t, w in warnings if t >= onset and affected & set(w["sensors"])]
        first_alert = alerts.first_alert(ad, sorted(affected), after=onset)
        # the same, on the pre-v0.6 instruments only (comparable with earlier reports)
        orig = sorted(c for c in affected if ad.has(c) and ad.spec(c).kind not in V06_KINDS)
        if len(orig) == len(affected):
            first_alert_orig = first_alert
        else:
            first_alert_orig = alerts.first_alert(ad, orig, after=onset) if orig else None
        if hits:
            t, w = hits[0]
            matched.update(x["id"] for _, x in hits)
            extra = [s for s in w["sensors"] if s not in affected]
            lead_alert = (first_alert - t).days if first_alert is not None else None
            rows.append({"event": e.event_id, "onset": onset.date(), "warning": t.date(),
                         "level": w["level"], "sensors": ", ".join(w["sensors"]),
                         "unaffected_named": (f"{', '.join(extra)} ({len(extra)}/"
                                              f"{len(w['sensors'])})") if extra else "-",
                         "n_unaffected": len(extra), "n_named": len(w["sensors"]),
                         "first_alert": first_alert.date() if first_alert is not None else "-",
                         "lead_vs_alert_d": lead_alert, "delay_vs_onset_d": (t - onset).days,
                         "lead_vs_alert_orig_d": (first_alert_orig - t).days
                         if first_alert_orig is not None else None})
        else:
            rows.append({"event": e.event_id, "onset": onset.date(), "warning": "missed",
                         "level": "-", "sensors": "-", "unaffected_named": "-",
                         "first_alert": first_alert.date() if first_alert is not None else "-",
                         "lead_vs_alert_d": None, "delay_vs_onset_d": None,
                         "lead_vs_alert_orig_d": None})
    # episodes: a WATCH and its ALERT name the same instruments
    episodes: dict[frozenset, list[dict]] = {}
    for _, w in warnings:
        episodes.setdefault(frozenset(w["sensors"]), []).append(w)
    false = [ws[0] for ws in episodes.values() if not any(w["id"] in matched for w in ws)]
    false_rows = [w for _, w in warnings if w["id"] not in matched]
    leads = [r["lead_vs_alert_d"] for r in rows if r["lead_vs_alert_d"] is not None]
    return {"rows": rows, "detected": sum(r["warning"] != "missed" for r in rows),
            "pre_onset": pre_onset_share(ad, beh), "reference_policy":
            {k: v for k, v in beh.get("reference_policy", {}).items() if k != "history"},
            "delays": [r["delay_vs_onset_d"] for r in rows if r["delay_vs_onset_d"] is not None],
            "slow_drift": _drift_score(ad, beh),
            "leads": [r["lead_vs_alert_d"] for r in rows if r["lead_vs_alert_d"] is not None],
            "n_events": len(rows), "false_warnings": len(false),
            "false_warning_rows": len(false_rows), "n_episodes": len(episodes),
            "false_detail": [f"{pd.Timestamp(w['raised_at']).date()} "
                             f"{_levels(episodes[frozenset(w['sensors'])])} "
                             f"{', '.join(w['sensors'])}" for w in false],
            "unaffected_named": sum(r.get("n_unaffected", 0) for r in rows),
            "named": sum(r.get("n_named", 0) for r in rows),
            "levels": {lv: sum(w["level"] == lv for _, w in warnings) for lv in ("WATCH", "ALERT")},
            "mspc": beh.get("mspc_exceedance", {}),
            "median_lead_vs_alert_d": float(np.median(leads)) if leads else None,
            "corrections": [f"{c['sensor_code']} ({c['reason'].split(':')[0]})"
                            for c in beh["corrections"]],
            "model_health": beh["model_health"]["status"]}


# Physical signature of each injected mechanism, per instrument class: (name, kinds, features,
# sign) with sign +1 = up, -1 = down, 0 = either, "down_or_weaker" = down, or the response to
# the driver became weaker.
_LEVEL = ("level", "trend")
_RESPONSE = ("driver_sensitivity", "driver_correlation")
_PIEZO = {"piezometer", "standpipe"}
_DEFORM = {"inclinometer", "gnss", "prism", "extensometer", "settlement_point", "convergence",
           "tiltmeter", "strain_gauge"}
PHYSICS: dict[str, list[tuple]] = {
    "drain_blockage": [("pore pressure up", _PIEZO, _LEVEL, 1),
                       ("drain flow down or less responsive", {"seepage_weir"},
                        _LEVEL + _RESPONSE, "down_or_weaker")],
    "internal_erosion": [("seepage up", {"seepage_weir"}, _LEVEL, 1),
                         ("wetting", {"soil_moisture"}, _LEVEL, 1),
                         ("pore pressure up", _PIEZO, _LEVEL, 1)],
    "pore_pressure_driven_movement": [("pore pressure up", _PIEZO, _LEVEL, 1),
                                      ("movement", _DEFORM, _LEVEL, 0)],
    "progressive_slope_failure": [("movement", _DEFORM, _LEVEL, 0)],
    "dewatering_failure": [("groundwater / pore pressure up", _PIEZO, _LEVEL, 1)],
    "excavation_induced_movement": [("movement / strut load", _DEFORM, _LEVEL, 0)],
    "groundwater_drawdown_settlement": [("groundwater down", _PIEZO, _LEVEL, -1),
                                        ("settlement / tilt", _DEFORM, _LEVEL, 0)],
    "subgrade_settlement": [("excess pore pressure", _PIEZO, _LEVEL, 1),
                            ("settlement", _DEFORM, _LEVEL, 0)],
}


def _term_hit(ch: dict, kind: str, term: tuple) -> bool:
    _, kinds, feats, sign = term
    if kind not in kinds or ch["feature"] not in feats:
        return False
    if sign == "down_or_weaker":
        if ch["feature"] in _RESPONSE:
            return abs(ch["after"] or 0) < abs(ch["before"] or 0)
        return ch["z"] < 0
    return sign == 0 or np.sign(ch["z"]) == sign


def event_terms(ad: AssetData, e) -> list[tuple]:
    """Physics terms expected for an event: the mechanism terms whose instrument class is among
    the affected instruments (deduplicated by name)."""
    kinds = {ad.spec(c).kind for c in e.expected_cause if ad.has(c)}
    out, seen = [], set()
    for h in dict.fromkeys(e.expected_cause.values()):
        for term in PHYSICS.get(h, []):
            if term[1] & kinds and term[0] not in seen:
                seen.add(term[0])
                out.append(term)
    return out


def explain_eval(ad: AssetData, beh: dict) -> dict:
    """Do the behaviour findings name the right zone, instruments and physics for each
    structural event, and how late?

    finding       the *earliest* finding that names at least one affected instrument and
                  started between 14 days before the event's first sensor onset and
                  MATCH_DAYS (90) after it (ties: the higher-ranked one). Data-quality findings
                  (departures that coincide with a quality fault, ``explain.is_data_quality``)
                  never count. Delay, level, physics and headline describe that finding,
                  i.e. the first one an engineer would have seen.
    within 30 d   the same finding started at most 30 days after the onset (found30, zone30)
    zone          the finding's instruments include an affected zone
    sensors       affected instruments named / affected; unaffected ones named
    physics       expected terms (``PHYSICS``) found among the finding's reported changes on
                  affected instruments / expected terms; 'headline' = the two strongest changes
                  both fit a term on an affected instrument
    unexplained   findings that match no event (any category): no shared instrument with an
                  event that started at most 14 days after the finding and at most MATCH_DAYS
                  before it
    """
    finds = beh.get("findings", [])
    rank = {f["id"]: i for i, f in enumerate(finds)}
    scored = [f for f in finds if not explain.is_data_quality(f)]
    rows = []
    events = [e for e in ad.events if e.category == "structural" and e.expected_cause]
    for e in events:
        onset = _onset(e)
        affected = set(e.expected_cause)
        zones = {ad.spec(c).zone for c in affected if ad.has(c)}
        cands = sorted((f for f in scored if set(f["sensors"]) & affected
                        and onset - pd.Timedelta(days=14)
                        <= pd.Timestamp(f["started"]).tz_convert(None)
                        <= onset + pd.Timedelta(days=MATCH_DAYS)),
                       key=lambda f: (pd.Timestamp(f["started"]), rank[f["id"]]))
        terms = event_terms(ad, e)
        if not cands:
            rows.append({"event": e.event_id, "found": False, "zone_ok": False,
                         "found30": False, "zone30": False,
                         "sensors": f"0/{len(affected)}", "unaffected": "-",
                         "physics": f"0/{len(terms)}", "headline_ok": False, "delay": None,
                         "level": "-", "confidence": "-", "text": "no finding"})
            continue
        f = cands[0]
        named = set(f["sensors"])
        kind = {c: ad.spec(c).kind for c in named}
        hit_terms = [t for t in terms
                     if any(ch["sensor_code"] in affected
                            and _term_hit(ch, kind[ch["sensor_code"]], t) for ch in f["changes"])]
        head = f["changes"][:2]
        headline_ok = bool(head) and all(
            ch["sensor_code"] in affected and any(_term_hit(ch, kind[ch["sensor_code"]], t)
                                                  for t in terms) for ch in head)
        extra = sorted(named - affected)
        delay = (pd.Timestamp(f["started"]).tz_convert(None) - onset).days
        zone_ok = bool({ad.spec(c).zone for c in named} & zones)
        rows.append({"event": e.event_id, "found": True, "zone_ok": zone_ok,
                     "found30": delay <= 30, "zone30": zone_ok and delay <= 30,
                     "sensors": f"{len(named & affected)}/{len(affected)}",
                     "unaffected": ", ".join(extra) or "-",
                     "physics": f"{len(hit_terms)}/{len(terms)}", "headline_ok": headline_ok,
                     "delay": delay, "level": f["level"], "confidence": f["confidence"],
                     "text": f["headline"]})
    unexplained = []
    for f in finds:
        t = pd.Timestamp(f["started"]).tz_convert(None)
        ok = any(set(f["sensors"]) & set(e.expected_cause)
                 and _onset(e) - pd.Timedelta(days=14) <= t
                 <= _onset(e) + pd.Timedelta(days=MATCH_DAYS) for e in ad.events)
        env = any(not e.expected_cause and abs((t - e.start).days) <= 30 for e in ad.events)
        if not ok:
            unexplained.append(f"{t.date()} {', '.join(f['sensors'])}"
                               + (" (data-quality finding)" if explain.is_data_quality(f)
                                  else "")
                               + (" (near an environmental event)" if env else ""))
    return {"rows": rows, "n_findings": len(finds), "unexplained": unexplained,
            "summary": beh.get("summary"), "track_record": beh.get("track_record"),
            "headlines": [f"[{f['level']} / {f['confidence']}] {f['headline']}" for f in finds]}


def _drift_score(ad: AssetData, beh: dict) -> dict:
    """Slow-drift flags vs ground truth: flagged after an affected instrument's onset (any
    event category) = expected; anything else (unaffected instrument, or before its onset) =
    unexplained."""
    onset: dict[str, pd.Timestamp] = {}
    for e in ad.events:
        for c in e.expected_cause:
            t = e.sensor_onsets.get(c, e.start)
            onset[c] = min(onset.get(c, t), t)
    hit, other = [], []
    for d in beh.get("slow_drift", []):
        since = pd.Timestamp(d["since"]).tz_convert(None)
        c = d["sensor_code"]
        (hit if c in onset and since >= onset[c] else other).append(f"{c} {since.date()}")
    return {"expected": hit, "unexplained": other}


def pre_onset_share(ad: AssetData, beh: dict) -> dict:
    """Share of days beyond the daily T2 / SPE limits between the end of the first-year
    reference and the first structural onset after it (no incident active, by ground truth).
    The chart values are scaled so that ``value > limit`` is an exceedance of the model in
    force that day."""
    m = beh.get("mspc") or {}
    if not m.get("timestamps"):
        return {"days": 0, "t2_share": None, "spe_share": None}
    days = pd.DatetimeIndex(pd.to_datetime(m["timestamps"])).tz_convert(None)
    ref_end = pd.Timestamp(beh["reference_end"]).tz_convert(None)
    onsets = [_onset(e) for e in ad.events if e.category == "structural" and e.expected_cause]
    later = [o for o in onsets if o > ref_end]
    stop = min(later) if later else days[-1] + pd.Timedelta(days=1)
    sel = np.asarray((days > ref_end) & (days < stop))
    if not sel.any():
        return {"days": 0, "t2_share": None, "spe_share": None}
    t2 = np.asarray(m["t2"], dtype=float)[sel]
    spe = np.asarray(m["spe"], dtype=float)[sel]
    return {"days": int(sel.sum()), "t2_share": round(float(np.mean(t2 > m["t2_limit"])), 4),
            "spe_share": round(float(np.mean(spe > m["spe_limit"])), 4)}


def _levels(ws: list[dict]) -> str:
    return "+".join(lv for lv in ("WATCH", "ALERT") if any(w["level"] == lv for w in ws))


def _mspc_share(m: dict) -> str:
    if not m:
        return "-"
    return " / ".join(f"{100 * m[k]:.0f} %" for k in ("t2_share", "spe_share", "ewma_share"))


# W (window days), U (refit every), G (guard band) tried on the development seed only
REFERENCE_GRID = ((365, 30, 60), (365, 14, 60), (365, 60, 60), (365, 30, 30), (365, 30, 90),
                  (270, 30, 60), (180, 30, 60), (180, 14, 30))


def reference_grid(ad: AssetData, grid=REFERENCE_GRID) -> list[dict]:
    """Behaviour early warning on one asset for every (W, U, G) of ``grid`` (rolling policy).
    Development seed only: this is how W, U and G were chosen."""
    names = ("REFERENCE_WINDOW_DAYS", "REFIT_EVERY_DAYS", "GUARD_BAND_DAYS")
    saved = {n: getattr(behaviour, n) for n in names}
    out = []
    try:
        for w, u, g in grid:
            for n, v in zip(names, (w, u, g), strict=True):
                setattr(behaviour, n, v)
            beh = behaviour._assess(ad, 14, "rolling")
            ew = early_warning_eval(ad, "rolling", beh)
            out.append({"W": w, "U": u, "G": g, "ew": ew})
    finally:
        for n, v in saved.items():
            setattr(behaviour, n, v)
    return out


def mspc_diagnosis(ad: AssetData) -> dict:
    """Why the frozen MSPC drifted (development seed): measured on the days between the end
    of the first-year reference and the first structural onset (no incident active).

    rms live / in-sample   residual RMS of unaffected instruments on those days over their
                           in-sample reference RMS (median); 1 = comparable
    rms live / CV          the same against cross-validated reference residuals
    seasonal R2            share of the live residual explained by annual harmonics (median;
                           a missing seasonal term would show here)
    |d corr|               mean absolute change of the residual correlations (reference vs
                           those days)
    exceed a / b / c       frozen MSPC: share of those days beyond the daily T2 or SPE limit
                           with (a) in-sample residuals and limits (round 2), (b) CV residuals
                           and in-sample limits, (c) CV residuals and CV limits (round 3)"""
    from ..analytics.baseline import cv_residuals

    built = behaviour.residual_matrix(ad)
    if built is None:
        return {}
    Z, base_end = built
    days = Z.index
    ref_end = min(base_end + pd.Timedelta(days=behaviour.CALIBRATION_DAYS),
                  days[0] + 0.75 * (days[-1] - days[0]))
    onsets = [_onset(e) for e in ad.events if e.category == "structural" and e.expected_cause]
    stop = min([o for o in onsets if o > ref_end], default=days[-1])
    faulty, _ = behaviour._faulty_days(ad, Z)
    clean = ~faulty.any(axis=1).to_numpy()
    ref = np.asarray(days <= ref_end) & clean
    live = np.asarray((days > ref_end) & (days < stop)) & clean
    if live.sum() < 20:
        return {}
    affected = {c for e in ad.events for c in e.expected_cause}
    Zin = pd.DataFrame({c: health.get_baseline(ad, c).residual_z() for c in Z.columns}
                       ).reindex(days)
    ratios_in, ratios_cv, r2 = [], [], []
    doy = 2 * np.pi * days.day_of_year.to_numpy() / 365.25
    H = np.column_stack([np.ones(len(days)), np.sin(doy), np.cos(doy)])
    for c in Z.columns:
        if c in affected:
            continue
        fit = health.get_baseline(ad, c)
        res = fit.frame["residual"].reindex(days).to_numpy()
        cvr = cv_residuals(ad, c).reindex(days).to_numpy()
        base = np.asarray(days <= fit.reference_end)
        ok = np.isfinite(res)
        rms = lambda v: float(np.sqrt(np.mean(np.square(v))))  # noqa: E731
        lv = res[live & ok]
        if len(lv) < 20:
            continue
        ratios_in.append(rms(lv) / rms(res[base & ok]))
        ratios_cv.append(rms(lv) / rms(cvr[base & ok]))
        beta = np.linalg.lstsq(H[live & ok], lv, rcond=None)[0]
        r2.append(1 - np.var(lv - H[live & ok] @ beta) / np.var(lv))
    un = [c for c in Z.columns if c not in affected]
    dcorr = None
    if len(un) >= 2:
        a = np.corrcoef(Z.loc[ref, un].to_numpy(), rowvar=False)
        b = np.corrcoef(Z.loc[live, un].fillna(0).to_numpy(), rowvar=False)
        dcorr = float(np.nanmean(np.abs(a - b)[~np.eye(len(un), dtype=bool)]))

    def share(model, X):
        t2, spe = model.stats(X)
        return float(np.mean((t2 > model.t2_limit) | (spe > model.spe_limit)))

    codes = list(Z.columns)
    Xin, Xcv = Zin.fillna(0).to_numpy(), Z.fillna(0).to_numpy()
    return {"n_unaffected": len(ratios_in), "live_days": int(live.sum()),
            "rms_in": float(np.median(ratios_in)) if ratios_in else None,
            "rms_cv": float(np.median(ratios_cv)) if ratios_cv else None,
            "seasonal_r2": float(np.median(r2)) if r2 else None, "dcorr": dcorr,
            "a": share(behaviour.fit_mspc(codes, Xin[ref], folds=0), Xin[live]),
            "b": share(behaviour.fit_mspc(codes, Xcv[ref], folds=0), Xcv[live]),
            "c": share(behaviour.fit_mspc(codes, Xcv[ref]), Xcv[live])}


def diagnosis_section(results: list[dict]) -> list[str]:
    rows = []
    for r in results:
        d = r.get("diagnosis") or {}
        if not d:
            continue
        f = lambda v, k=2: "-" if v is None else f"{v:.{k}f}"  # noqa: E731
        rows.append([r["type"], d["live_days"], d["n_unaffected"], f(d["rms_in"]),
                     f(d["rms_cv"]), f(d["seasonal_r2"]), f(d["dcorr"]),
                     f"{_pct(d['a'])} / {_pct(d['b'])} / {_pct(d['c'])}"])
    if not rows:
        return []
    return ["## Why the frozen MSPC drifted (development seed)", "",
            "Measured on the days between the end of the first-year reference and the first "
            "structural onset (no incident active). rms = residual RMS of unaffected "
            "instruments on those days over their reference RMS, in-sample (round 2 input) and "
            "cross-validated (round 3 input). Seasonal R2 = live residual variance explained "
            "by annual harmonics. |d corr| = mean change of residual correlations. Exceed = "
            "share of those days beyond the daily T2 or SPE limit of the frozen model: (a) "
            "in-sample residuals and limits, (b) CV residuals with in-sample limits, (c) CV "
            "residuals and CV limits.", "",
            *_table(["asset type", "days", "unaffected instruments", "rms live / in-sample",
                     "rms live / CV", "seasonal R2", "|d corr|", "exceed a / b / c"], rows),
            ""]


def pelt_section() -> list[str]:
    rng = np.random.default_rng(0)
    rows = []
    for n in (2000, 8000):
        x = np.concatenate([rng.normal(rng.normal(0, 3), 1, 400) for _ in range(n // 400)])
        pen = changepoint.bic_penalty(x, 2.0)
        t0 = time.perf_counter()
        a = changepoint.pelt(x, pen, 5)
        t_pelt = time.perf_counter() - t0
        t0 = time.perf_counter()
        b = changepoint.optimal_partitioning(x, pen, 5)
        t_op = time.perf_counter() - t0
        rows.append([n, "yes" if a == b else "NO", f"{t_pelt:.2f}", f"{t_op:.2f}"])
    return ["## Changepoints (PELT vs exact optimal partitioning)", "",
            *_table(["n", "identical", "PELT s", "exact s"], rows), ""]


# --------------------------------------------------------------------------- main
def _pct(v) -> str:
    return "-" if v is None else f"{100 * v:.0f} %"


def _policy_row(label: str, policy: str, ew: dict) -> list:
    m, po, rp = ew["mspc"], ew["pre_onset"], ew["reference_policy"]
    before = sum(v >= 0 for v in ew["leads"])
    return [label, policy, f"{_pct(m.get('t2_share'))} / {_pct(m.get('spe_share'))}",
            f"{_pct(po['t2_share'])} / {_pct(po['spe_share'])} ({po['days']} d)",
            f"{_pct(m.get('clean_t2_share'))} / {_pct(m.get('clean_spe_share'))} "
            f"({m.get('clean_days', 0)} d)",
            f"{ew['detected']}/{ew['n_events']}", ew["false_warnings"],
            ", ".join(map(str, ew["leads"])) or "-", f"{before}/{len(ew['leads'])}",
            ", ".join(map(str, ew["delays"])) or "-", ew["levels"]["ALERT"],
            ew["model_health"],
            f"{rp.get('refits', 0)} ({rp.get('refits_kept_previous', 0)} kept)",
            ", ".join(ew["slow_drift"]["unexplained"]) or "-"]


POLICY_HEADER = ["seed", "reference", "post-ref exceed T2 / SPE", "pre-onset exceed T2 / SPE",
                 "guard-clean exceed T2 / SPE", "detected", "false warning episodes",
                 "lead vs health ALERT d", "warning first", "delay vs onset d", "ALERT rows",
                 "model health", "refits", "slow drift unexplained"]


TARP_PASS_DAYS = 1.0        # a crossing within +-1 day of the truth passes
TARP_MATCH_DAYS = 14.0      # crossings further away than this count as missed + spurious
TARP_N_OF_M = 0.8           # "N of M" persistence option, chosen on dev seed 7 (0.7-0.9 tried)
STORM_WINDOW_DAYS = (1, 14)  # storm window [start - 1 d, start + 14 d] (as the scenario truth)


def _tarp_variant(ad: AssetData, truth: dict, persistence: float | None,
                  storm: pd.Timestamp | None, fraction: float = 1.0) -> dict:
    rows, errors, n_truth, passed, spurious, storm_x, caveats = [], [], 0, 0, 0, 0, 0
    extras: list[str] = []
    sensor_years = 0.0
    for code in sorted(ad.tarp_plans):
        res = tarp.evaluate_sensor(ad, code, persistence_hours=persistence,
                                   persistence_fraction=fraction)
        if res is None or code not in truth:
            continue
        ts = ad.get_series(code)["timestamp"]
        sensor_years += (ts.iloc[-1] - ts.iloc[0]) / pd.Timedelta(days=365.25) if len(ts) else 0
        det = [{**c, "t": tarp._ts(c["at"])} for c in res["status"]["crossings"]]
        caveats += sum(c["data_quality_caveat"] for c in det)
        rank = {lv["name"]: lv["rank"] for lv in tarp._levels(ad.tarp_plans[code])}

        def up(c: dict, rank: dict = rank) -> bool:
            return rank[c["to_level"]] > rank[c["from_level"]]

        used: set[int] = set()
        for tr in truth[code]:
            n_truth += 1
            t_true = tarp._ts(tr["at"])
            # same target level and direction (the from-level may differ when noise touched an
            # intermediate level first; that extra crossing then counts as spurious)
            cands = [(abs((c["t"] - t_true) / pd.Timedelta(days=1)), k) for k, c in enumerate(det)
                     if k not in used and c["to_level"] == tr["to_level"] and up(c) == up(tr)]
            cands = [x for x in cands if x[0] <= TARP_MATCH_DAYS]
            if not cands:
                rows.append([code, f"{tr['from_level']}->{tr['to_level']}",
                             str(t_true)[:16], "missed", "-", "no"])
                continue
            _, k = min(cands)
            used.add(k)
            err = (det[k]["t"] - t_true) / pd.Timedelta(days=1)
            errors.append(err)
            ok = abs(err) <= TARP_PASS_DAYS
            passed += ok
            rows.append([code, f"{tr['from_level']}->{tr['to_level']}", str(t_true)[:16],
                         str(det[k]["t"])[:16], f"{err:+.2f}", "yes" if ok else "no"])
        extra = [c for k, c in enumerate(det) if k not in used]
        spurious += len(extra)
        extras += [f"{code} {c['at'][:16]} {c['from_level']}->{c['to_level']}"
                   + (" (caveat)" if c["data_quality_caveat"] else "") for c in extra]
        if storm is not None:
            lo = storm - pd.Timedelta(days=STORM_WINDOW_DAYS[0])
            hi = storm + pd.Timedelta(days=STORM_WINDOW_DAYS[1])
            truth_in_storm = any(lo <= tarp._ts(tr["at"]) <= hi for tr in truth[code])
            if not truth_in_storm:
                storm_x += sum(lo <= c["t"] <= hi for c in det)
    return {"rows": rows, "n_truth": n_truth, "passed": passed, "errors": errors,
            "spurious": spurious, "sensor_years": sensor_years, "storm": storm_x,
            "caveats": caveats, "extras": extras,
            "spurious_per_sy": spurious / sensor_years if sensor_years else float("nan")}


def tarp_eval(ad: AssetData, gen) -> dict | None:
    """TARP crossings vs the scenario's ``tarp_truth`` with the plans' persistence and with
    0 h. None when the scenario defines no plan for this asset."""
    truth = getattr(gen, "tarp_truth", None) or {}
    if not ad.tarp_plans or not truth:
        return None
    storm = next((e.start for e in ad.events if e.event_id == "EV-STORM"), None)
    pers = sorted({float(t.get("persistence_hours") or 0) for p in ad.tarp_plans.values()
                   for lv in tarp._levels(p) for t in lv["triggers"]})
    return {"plan": _tarp_variant(ad, truth, None, storm),
            "zero": _tarp_variant(ad, truth, 0.0, storm),
            "n_of_m": _tarp_variant(ad, truth, None, storm, TARP_N_OF_M),
            "persistence": pers, "storm": storm is not None,
            "sensors": sorted(c for c in ad.tarp_plans if c in truth)}


def _tarp_summary_row(label: str, variant: str, v: dict) -> list:
    errs = np.abs(v["errors"]) if v["errors"] else None
    return [label, variant, f"{v['passed']}/{v['n_truth']}",
            "-" if errs is None else f"{np.median(errs):.2f}",
            "-" if errs is None else f"{np.max(errs):.2f}",
            v["spurious"], f"{v['spurious_per_sy']:.2f}", v["storm"], v["caveats"]]


def tarp_section(results: list[tuple[int, dict]]) -> list[str]:
    if not results:
        return []
    summary, detail, extras = [], [], []
    for seed, r in results:
        label = f"{seed} (dev)" if seed == DEV_SEED else f"{seed} (held out)"
        pers = ", ".join(f"{p:g}" for p in r["persistence"]) or "0"
        summary.append(_tarp_summary_row(label, f"plan ({pers} h)", r["plan"]))
        summary.append(_tarp_summary_row(label, "persistence 0 h", r["zero"]))
        summary.append(_tarp_summary_row(label, f"plan, {TARP_N_OF_M:.0%} of readings",
                                         r["n_of_m"]))
        detail += [[label, *row] for row in r["plan"]["rows"]]
        extras.append(f"- seed {seed}: " + ("; ".join(r["plan"]["extras"]) or "none"))
    return ["### Design TARP (v0.6 Phase 2)", "",
            "TARP plans and expected crossings (`tarp_truth`, crossings of the noise-free "
            "signal) come from the scenario; nothing was tuned, on any seed. A detected "
            "crossing is matched to the nearest unused truth crossing with the same levels "
            f"within {TARP_MATCH_DAYS:g} days; pass = |error| <= {TARP_PASS_DAYS:g} day. "
            "Spurious = detected crossings matched to no truth (per sensor-year of record on "
            f"the instruments with a plan). Storm = crossings from {STORM_WINDOW_DAYS[0]} day "
            f"before to {STORM_WINDOW_DAYS[1]} days after EV-STORM starts on instruments whose "
            "truth has no crossing there (must be 0). "
            "Caveat = crossings flagged with a data-quality fault (kept, never suppressed). "
            "The design signal is separate from the statistical health; RCA lists the TARP "
            "level as an evidence line ('Design TARP Amber since ...') without changing any "
            "hypothesis score in this phase.", "",
            "Persistence variants: 'plan' = the plan's persistence, strict (the condition true "
            "at every reading for P hours; the default and the scenario's reference semantics); "
            "'0 h' = every persistence set to 0; "
            f"'{TARP_N_OF_M:.0%} of readings' = an evaluated option (`persistence_fraction`), "
            "true now and in at least that share of the readings of the last P hours, chosen on "
            "dev seed 7 only. The truth is the crossing of the noise-free signal, so a slow climb "
            "through a threshold is late on noisy readings by roughly noise / rate: strict "
            "persistence pays this delay, 0 h pays it in spurious crossings.", "",
            *_table(["seed", "persistence", "pass (+-1 d)", "median |err| d", "max |err| d",
                     "spurious", "spurious / sensor-year", "storm crossings", "caveats"],
                    summary), "",
            "Crossings with the plan's persistence:", "",
            *_table(["seed", "sensor", "crossing", "truth", "detected", "error d", "pass"],
                    detail), "", "Spurious crossings with the plan's persistence:", "", *extras,
            ""]


def evaluate_type(typ: str, seeds: tuple[int, ...], quick: bool, grid: bool = False) -> dict:
    """Every section for one asset type (runs in a worker process)."""
    t0 = time.perf_counter()
    rca_rows, ew_rows, ew_summary, policy_rows, totals = [], [], [], [], []
    new_rows, reduction_rows, tarp_rows = [], [], []
    explain_rows, explain_summary, explain_totals = [], [], []
    headlines: dict = {}
    for seed in seeds:
        ad, gen = generate(typ, seed)
        r = rca_eval(ad)
        label = f"{seed} (dev)" if seed == DEV_SEED else f"{seed} (held out)"
        nw = r["new"]
        new_rows += [[label, *row] for row in nw["rows"]]
        rca_rows.append([label, f"{r['hits']}/{r['n']}",
                         f"{nw['hits']}/{nw['n']}" if nw["n"] else "-",
                         len(r["false_alarms"]),
                         ", ".join(r["false_alarms"]) or "-", "; ".join(r["misses"]) or "-"])
        beh = behaviour.assess(ad)
        ew = early_warning_eval(ad, beh=beh)
        ew_summary.append((seed, ew))
        ex = explain_eval(ad, beh)
        tr = ex["track_record"] or {}
        tr_ok = (tr.get("confirmed", 0) + tr.get("false_alarms", 0) == tr.get("warnings", 0)
                 and tr.get("missed") == ew["n_events"] - ew["detected"]
                 and tr.get("false_alarms") == ew["false_warnings"])
        for row in ex["rows"]:
            explain_rows.append([label, row["event"], "yes" if row["found"] else "no",
                                 "-" if row["delay"] is None else row["delay"], row["level"],
                                 row["confidence"], "yes" if row["zone_ok"] else "no",
                                 row["sensors"], row["unaffected"], row["physics"],
                                 "yes" if row["headline_ok"] else "no"])
        explain_summary.append(
            f"- seed {seed} ({'dev' if seed == DEV_SEED else 'held out'}): "
            f"{ex['n_findings']} finding(s), {len(ex['unexplained'])} matching no event"
            + (": " + "; ".join(ex["unexplained"]) if ex["unexplained"] else "")
            + f". Track record ({tr.get('basis')}): {tr.get('warnings')} warning episode(s), "
              f"{tr.get('confirmed')} confirmed, {tr.get('false_alarms')} false, "
              f"{tr.get('missed')} missed, median lead vs health ALERT "
              f"{tr.get('median_lead_days_vs_health_alert')} d, vs onset "
              f"{tr.get('median_lead_days_vs_onset')} d; consistent with the early-warning "
              f"table: {'yes' if tr_ok else 'NO'}. Asset status: "
              f"{(ex['summary'] or {}).get('status')}")
        explain_totals.append({"seed": seed, "type": typ, "rows": ex["rows"],
                               "unexplained": len(ex["unexplained"]),
                               "findings": ex["n_findings"]})
        if seed == DEV_SEED:
            headlines = {"summary": ex["summary"], "findings": ex["headlines"],
                         "track_record": tr}
        ewf = early_warning_eval(ad, "frozen")
        policy_rows += [_policy_row(label, "frozen", ewf), _policy_row(label, "rolling", ew)]
        totals.append({"seed": seed, "frozen": _totals(ewf), "rolling": _totals(ew)})
        for row in ew["rows"]:
            ew_rows.append([label, row["event"], row["onset"], row["warning"], row["level"],
                            row["sensors"], row["unaffected_named"], row["first_alert"],
                            "-" if row["lead_vs_alert_d"] is None else row["lead_vs_alert_d"],
                            "-" if row["delay_vs_onset_d"] is None else row["delay_vs_onset_d"],
                            "-" if row.get("lead_vs_alert_orig_d") is None
                            else row["lead_vs_alert_orig_d"]])
        if seed == DEV_SEED:
            dev_ad, dev_gen, dev_rca = ad, gen, r
            diagnosis = mspc_diagnosis(ad)
        if _has_reduction(gen):
            reduction_rows.append((seed, reduction_eval(ad, gen)))
        tr_eval = tarp_eval(ad, gen)
        if tr_eval is not None:
            tarp_rows.append((seed, tr_eval))
    grid_rows = []
    if grid:
        for g in reference_grid(dev_ad):
            grid_rows.append([f"{g['W']} / {g['U']} / {g['G']}",
                              *_policy_row("7 (dev)", "rolling", g["ew"])[2:]])
    lg = lag_eval(dev_ad, dev_gen, QUICK_LAG_PAIRS if quick else MAX_LAG_PAIRS)
    hy = hysteresis_eval(dev_ad, dev_gen)
    fc = forecast_eval(dev_ad, with_cqr=not quick)
    lines = [f"## {typ}", "",
             "### Root cause analysis", "",
             "Top hypothesis vs injected ground truth for every response instrument. "
             "False alarm = an unaffected instrument not reported OK. 'RCA correct' and the "
             "false alarms cover the pre-v0.6 instruments only (comparable with earlier "
             "reports); the v0.6 reduction-layer instruments are counted in their own column "
             "and listed below the table.", "",
             *_table(["seed", "RCA correct (pre-v0.6)", "RCA v0.6 instruments", "false alarms",
                      "which", "misses"], rca_rows), "",
             *(["v0.6 reduction-layer instruments (analysed on their reduced series):", "",
                *_table(["seed", "sensor", "kind", "expected", "top hypothesis", "correct",
                         "health"], new_rows), ""] if new_rows else []),
             *reduction_section(reduction_rows),
             *tarp_section(tarp_rows),
             "### Behavioural early warning", "",
             "Warnings of `behaviour.assess` vs structural events. Lead = first health-check "
             "ALERT on an affected instrument after the onset minus the warning (days, positive "
             "= warning first); delay = warning minus first sensor onset. A warning is an "
             "episode: WATCH, escalated to ALERT only when an MSPC EWMA exceedance *starts* "
             "within 14 days of it. False warnings are counted per episode. 'unaffected named' "
             "lists instruments in the matching warning that the event does not affect.", "",
             *_table(["seed", "event", "onset", "warning", "level", "warning sensors",
                      "unaffected named", "first health ALERT", "lead d", "delay d",
                      "lead d (pre-v0.6 instruments)"], ew_rows),
             ""]
    for seed, ew in ew_summary:
        label = "dev" if seed == DEV_SEED else "held out"
        lines.append(f"- seed {seed} ({label}): {ew['detected']}/{ew['n_events']} detected, "
                     f"{ew['false_warnings']} false warning episode(s) of {ew['n_episodes']} "
                     f"({ew['levels']['WATCH']} WATCH, {ew['levels']['ALERT']} ALERT rows)"
                     + (": " + "; ".join(ew["false_detail"]) if ew["false_detail"] else "")
                     + f"; corrections: {', '.join(ew['corrections']) or '-'}; model health "
                       f"{ew['model_health']}; MSPC post-reference exceedance share (T2 / SPE / "
                       f"EWMA) {_mspc_share(ew['mspc'])} of "
                       f"{ew['mspc'].get('post_reference_days', 0)} days; unaffected "
                       f"instruments named by matched warnings "
                       f"{ew['unaffected_named']}/{ew['named']}")
    lines += ["", "### Behaviour findings vs ground truth", "",
              "Finding per structural event = the *earliest* finding that names at least one "
              "affected instrument and started between 14 days before the first sensor onset "
              "and 90 days after it (data-quality findings excluded); the delay column shows "
              "how late. zone = it names an "
              "affected zone; sensors = affected instruments named / affected; physics = "
              "expected mechanism terms (e.g. drain blockage: pore pressure up, drain flow down "
              "or less responsive) found among its reported changes; headline = the two "
              "strongest changes both fit the mechanism on affected instruments. Delay = "
              "finding start minus first sensor onset (days).", "",
              *_table(["seed", "event", "found", "delay d", "level", "confidence", "zone",
                       "sensors", "unaffected named", "physics", "headline"], explain_rows),
              "", *explain_summary]
    lines += ["", "### Behaviour reference: frozen vs rolling", "",
              "Same pipeline, MSPC reference frozen at the first year (+ 90 calibration days) or "
              "rolling with the guard (W / U / G = "
              f"{behaviour.REFERENCE_WINDOW_DAYS} / {behaviour.REFIT_EVERY_DAYS} / "
              f"{behaviour.GUARD_BAND_DAYS} d). Pre-onset = days between the end of the "
              "first-year reference and the first structural onset after it (no incident "
              "active by ground truth); guard-clean = days with no warning, health ALERT, "
              "quality fault or correction. 'warning first' = matched warnings raised on or "
              "before the first health ALERT. 'slow drift unexplained' = slow_drift flags on "
              "instruments that are unaffected or before their onset.", "",
              *_table(POLICY_HEADER, policy_rows), ""]
    if grid_rows:
        lines += ["### Reference parameters W / U / G (development seed only)", "",
                  "Rolling policy for each window W, refit cadence U and guard band G tried; "
                  "the chosen values are in the table above.", "",
                  *_table(["W / U / G d", *POLICY_HEADER[2:]], grid_rows), ""]
    grades = ", ".join(f"{g} {v[0]}/{v[1]}" for g, v in sorted(lg["grades"].items()))
    lines += ["", "### Lag (development seed, unaffected instruments)", "",
              *_table(["sensor", "driver", "true h", "estimate h", "agree", "confidence",
                       "consensus CI h", "verdict"], lg["rows"]), "",
              f"**{lg['correct']}/{lg['scored']} correct, {lg['abstained']} abstained, "
              f"{lg['wrong']} wrong.** Truth inside the consensus interval (+- tolerance): "
              f"{lg['in_ci']}/{lg['with_ci']}. Correct by confidence grade: {grades or '-'}.",
              "", "### Hysteresis consensus (development seed)", "",
              *_table(["sensor", "load", "cycles", "Lloyd HI", "Zuecco ratio", "signed area",
                       "hysteretic", "direction", "phase lag h", "true lag h"], hy), "",
              "### Forecast (QRA + conformal, held-out final 15 %, target 90 %)", "",
              *_table(["sensor", "coverage", "raw QRA coverage", "pinball", "Winkler", "CRPS",
                       "max PIT bin dev", "CQR + adaptive (old)"], fc), ""]
    dev_ew = ew_summary[0][1]
    leads = [r for r in ew_rows if r[0].startswith(f"{DEV_SEED} ") and r[8] != "-"]
    held = [ew for seed, ew in ew_summary if seed != DEV_SEED]
    summary = [typ, f"{lg['correct']}/{lg['scored']} ({lg['abstained']} abst.)",
               f"{dev_rca['hits']}/{dev_rca['n']}",
               " / ".join(r[1] for r in rca_rows[1:]) or "-",
               len(dev_rca["false_alarms"]),
               f"{dev_ew['detected']}/{dev_ew['n_events']}",
               ", ".join(str(r[8]) for r in leads) or "-",
               dev_ew["false_warnings"],
               _mspc_share(dev_ew["mspc"]), dev_ew["model_health"],
               " / ".join(f"{ew['detected']}/{ew['n_events']}, {ew['false_warnings']} FW"
                          for ew in held) or "-",
               "-" if not fc else f"{np.mean([r[1] for r in fc]):.3f}",
               "-" if not fc else f"{np.mean([r[3] for r in fc]):.3g}",
               f"{time.perf_counter() - t0:.0f}"]
    return {"type": typ, "lines": lines, "summary": summary, "totals": totals,
            "diagnosis": diagnosis, "explain": explain_totals, "headlines": headlines,
            "tarp": tarp_rows}


def _totals(ew: dict) -> dict:
    return {"detected": ew["detected"], "events": ew["n_events"],
            "first": sum(v >= 0 for v in ew["leads"]), "leads": list(ew["leads"]),
            "fw": ew["false_warnings"], "alerts": ew["levels"]["ALERT"],
            "pre": ew["pre_onset"], "health": ew["model_health"]}


def totals_section(results: list[dict]) -> list[str]:
    """Early-warning totals per reference policy, development and held-out seeds apart."""
    rows = []
    for policy in ("frozen", "rolling"):
        for name, dev in (("dev seed 7", True), ("held-out seeds", False)):
            ts = [t[policy] for r in results for t in r.get("totals", [])
                  if (t["seed"] == DEV_SEED) == dev]
            if not ts:
                continue
            leads = [v for t in ts for v in t["leads"]]
            pre = [t["pre"] for t in ts if t["pre"]["days"]]
            pre_t2 = float(np.mean([x["t2_share"] for x in pre])) if pre else None
            pre_spe = float(np.mean([x["spe_share"] for x in pre])) if pre else None
            health: dict[str, int] = {}
            for t in ts:
                health[t["health"]] = health.get(t["health"], 0) + 1
            rows.append([policy, name, f"{sum(t['detected'] for t in ts)}/"
                         f"{sum(t['events'] for t in ts)}",
                         f"{sum(t['first'] for t in ts)}/{len(leads)}",
                         "-" if not leads else f"{np.median(leads):.0f}",
                         sum(t["fw"] for t in ts), sum(t["alerts"] for t in ts),
                         f"{_pct(pre_t2)} / {_pct(pre_spe)}",
                         ", ".join(f"{k} {v}" for k, v in sorted(health.items()))])
    if not rows:
        return []
    return ["## Early warning totals: frozen vs rolling reference", "",
            "Over all asset types. Pre-onset exceedance = mean over assets of the share of days "
            "beyond the daily T2 / SPE limits before the first structural onset. Round 2 "
            "(frozen reference, in-sample inputs and limits; previous report): 24/27 detected, "
            "warning before the first health ALERT in 3/24, post-reference exceedance 89-100 % "
            "on every asset (dev), model health retrain_recommended on every asset (dev).", "",
            *_table(["reference", "seeds", "detected", "warning before health ALERT",
                     "median lead d", "false warning episodes", "ALERT rows",
                     "pre-onset exceed T2 / SPE", "model health"], rows), ""]


def tarp_totals_section(results: list[dict]) -> list[str]:
    rows = []
    for r in results:
        for seed, t in r.get("tarp") or ():
            label = f"{seed} (dev)" if seed == DEV_SEED else f"{seed} (held out)"
            for key, name in (("plan", "plan"), ("zero", "0 h"),
                              ("n_of_m", f"plan, {TARP_N_OF_M:.0%} of readings")):
                v = t[key]
                rows.append([r["type"], label, name, len(t["sensors"]),
                             f"{v['passed']}/{v['n_truth']}", v["spurious"],
                             f"{v['spurious_per_sy']:.2f}", v["storm"]])
    if not rows:
        return ["## Design TARP totals (v0.6 Phase 2)", "",
                "No asset type defines TARP plans with expected crossings yet.", ""]
    return ["## Design TARP totals (v0.6 Phase 2)", "",
            "Per asset type and seed, with the plans' persistence and with 0 h (details in the "
            "asset sections). Plans and truth come from the scenario; nothing tuned.", "",
            *_table(["asset type", "seed", "persistence", "sensors", "pass (+-1 d)",
                     "spurious", "spurious / sensor-year", "storm crossings"], rows), ""]


def explain_totals_section(results: list[dict]) -> list[str]:
    """Findings scoring totals per seed group (90-day and 30-day match windows, delays), and
    example headlines (development seed)."""
    rows, late = [], []
    for name, dev in (("dev seed 7", True), ("held-out seeds", False)):
        ex = [t for r in results for t in r.get("explain", []) if (t["seed"] == DEV_SEED) == dev]
        if not ex:
            continue
        evs = [row for t in ex for row in t["rows"]]
        phys = [tuple(map(int, row["physics"].split("/"))) for row in evs]
        delays = [r["delay"] for r in evs if r["delay"] is not None]
        late += [f"{t['type']} s{t['seed']} {r['event']} {r['delay']} d" for t in ex
                 for r in t["rows"] if r["delay"] is not None and r["delay"] > 30]
        rows.append([name, len(evs), sum(r["found"] for r in evs),
                     sum(r["zone_ok"] for r in evs), sum(r["found30"] for r in evs),
                     sum(r["zone30"] for r in evs),
                     "-" if not delays else f"{np.median(delays):.0f}",
                     "-" if not delays else max(delays),
                     f"{sum(int(r['sensors'].split('/')[0]) for r in evs)}/"
                     f"{sum(int(r['sensors'].split('/')[1]) for r in evs)}",
                     sum(r["unaffected"] != "-" for r in evs if r["found"]),
                     f"{sum(a for a, _ in phys)}/{sum(b for _, b in phys)}",
                     sum(r["headline_ok"] for r in evs),
                     f"{sum(t['unexplained'] for t in ex)}/{sum(t['findings'] for t in ex)}"])
    if not rows:
        return []
    out = ["## Behaviour findings totals", "",
           "Over all asset types, structural events only (per-type tables below). An event "
           "is found when a finding naming at least one affected instrument started between "
           "14 days before its first sensor onset and 90 days (or 30 days) after it; delay "
           "and the other columns describe the earliest such finding (data-quality findings "
           "never count). 'findings matching no event' = no shared instrument with an event "
           "(any category) whose onset is at most 14 days after and 90 days before the "
           "finding. Findings later than 30 days: "
           + (", ".join(late) or "none") + ". The dam drain-blockage (EV-DRAIN) findings are "
           "about two months late on every seed: the departure score needs the slow "
           "pore-pressure rise to exceed the reference spread for two windows.", "",
           *_table(["seeds", "events", "found 90 d", "zone right 90 d", "found 30 d",
                    "zone right 30 d", "median delay d", "max delay d", "affected named",
                    "findings naming unaffected", "physics terms", "headline fits",
                    "findings matching no event"], rows), "",
           "## Example behaviour headlines (development seed 7)", "",
           "What an engineer sees: the asset summary, every finding headline (level / "
           "confidence) and the track record, for a human to judge.", ""]
    for r in results:
        h = r.get("headlines") or {}
        if not h:
            continue
        s = h.get("summary") or {}
        tr = h.get("track_record") or {}
        out += [f"### {r['type']}", "",
                f"- **Summary ({s.get('status')}, since {(s.get('since') or '-')[:10]}):** "
                f"{s.get('headline')}",
                *[f"- {line}" for line in h.get("findings", [])[:10]],
                f"- **Track record ({tr.get('basis')}):** {tr.get('warnings')} warning "
                f"episode(s), {tr.get('confirmed')} confirmed, {tr.get('false_alarms')} false "
                f"alarm(s), {tr.get('missed')} missed, median lead vs health ALERT "
                f"{tr.get('median_lead_days_vs_health_alert')} d, vs onset "
                f"{tr.get('median_lead_days_vs_onset')} d", ""]
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true",
                        help="dev seed only, fewer lag pairs, no old-CQR comparison")
    parser.add_argument("--types", nargs="*", default=list(ASSET_TYPES))
    parser.add_argument("--report", default=str(REPORT))
    parser.add_argument("--jobs", type=int, default=min(5, max(1, (os.cpu_count() or 2) // 2)))
    parser.add_argument("--no-grid", action="store_true",
                        help="skip the W / U / G reference grid (dev seed; full run only)")
    args = parser.parse_args()
    seeds = (DEV_SEED,) if args.quick else (DEV_SEED, *HELDOUT_SEEDS)
    grid = not args.quick and not args.no_grid
    t_start = time.perf_counter()
    if args.jobs > 1:
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            futures = [pool.submit(evaluate_type, t, seeds, args.quick, grid)
                       for t in args.types]
            results = [f.result() for f in futures]
    else:
        results = [evaluate_type(t, seeds, args.quick, grid) for t in args.types]
    for r in results:
        print(f"{r['type']}: done in {r['summary'][-1]}s", flush=True)

    summary = [r["summary"] for r in results]
    out = ["# Analytics validation report", "",
           "Generated by `python -m sensorsense.validation"
           + (" --quick" if args.quick else "") + "` from the scenario registry "
           "(2 years hourly per asset, injected incidents = ground truth). Rules were tuned on "
           f"seed {DEV_SEED} only; held-out seeds {', '.join(map(str, HELDOUT_SEEDS))} are "
           "evaluated, not tuned" + (" (not run in --quick)" if args.quick else "") + ".", "",
           "## Summary (development seed 7 unless stated)", "",
           *_table(["asset type", "lag correct", "RCA correct", "RCA held-out seeds",
                    "false alarms", "EW detected", "EW lead vs health ALERT d",
                    "false warning episodes", "MSPC post-ref exceed T2 / SPE / EWMA",
                    "model health", "EW held-out seeds", "forecast coverage (90 %)",
                    "forecast pinball", "runtime s"], summary), "",
           f"Total wall time {time.perf_counter() - t_start:.0f} s with {args.jobs} worker(s).",
           "", *totals_section(results), *tarp_totals_section(results),
           *explain_totals_section(results),
           *diagnosis_section(results),
           *[line for r in results for line in r["lines"]], *pelt_section()]
    Path(args.report).write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(out[:12 + len(summary)]))


if __name__ == "__main__":
    main()
