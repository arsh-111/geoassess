"""Adaptive early detection (analytics/adaptive.py) vs the health check, on the synthetic assets.

    PYTHONPATH=src python -m sensorsense.validation.adaptive      # writes eval/adaptive_report.md

Per structural incident and affected response instrument, the detection delay (days from that
instrument's onset to the first flag, within 90 days) of:

    static    the health check replayed day by day (WATCH or ALERT, ``alerts.daily_status``)
              -- a flag episode must *start* at or after the onset to count
    adaptive  the CUSUM alarm of ``health.adaptive_frame``

False alarms: flag *episodes* starting in clean periods, per sensor-year. A clean period is after
the baseline reference year and before the first onset of any non-environmental event on that
instrument (environmental extremes such as the storm stay in: flagging them is a false alarm).

The CUSUM decision interval H is chosen on development seed 7 only (the smallest H that detects
as many incidents as the static rule with a false-alarm rate no worse than its); held-out seeds
11 and 23 are evaluated once with that H.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..analytics import adaptive, alerts, health
from ..contracts.catalog import ASSET_TYPES
from .analytics import DEV_SEED, HELDOUT_SEEDS, _onset, _table, generate

REPORT = Path(__file__).resolve().parents[3] / "eval" / "adaptive_report.md"
H_GRID = (4.0, 6.0, 8.0, 10.0, 12.0, 16.0, 20.0, 24.0, 32.0)
WITHIN_DAYS = 90


def _episode_starts(flag: pd.Series) -> list[pd.Timestamp]:
    return [s for s, _ in adaptive.episodes(flag)]


def _first(flag: pd.Series, onset: pd.Timestamp) -> int | None:
    """Days from onset to the first flag episode that *starts* within WITHIN_DAYS of it (a
    flag already on before the onset is not a detection of this incident)."""
    end = onset + pd.Timedelta(days=WITHIN_DAYS)
    hits = [t for t in _episode_starts(flag) if onset <= t <= end]
    return None if not hits else int((hits[0] - onset).days)


def _signals(ad, code: str, h: float) -> tuple[pd.Series, pd.Series] | None:
    fit = health.try_baseline(ad, code)
    if fit is None:
        return None
    st = alerts.daily_status(ad, code)
    static = (st["level"] >= 1) if not st.empty else pd.Series(dtype=bool)
    resets = ad.memo(("regime_resets",), lambda: adaptive.regime_resets(ad.driver_frame("D")))
    frame = adaptive.detect(fit.frame["residual"], fit.residual_sigma, fit.residual_rho,
                            start=fit.reference_end, resets=resets, h=h)
    idx = frame.index.union(static.index)
    return (static.reindex(idx, fill_value=False).astype(bool),
            frame["alarm"].reindex(idx, fill_value=False).astype(bool))


def evaluate(ad, h: float) -> dict:
    structural = [e for e in ad.events if e.category == "structural" and e.expected_cause]
    rows = []
    signals = {}
    for c in ad.list_codes(include_drivers=False):
        sig = _signals(ad, c, h)
        if sig is not None:
            signals[c] = sig
    for e in structural:
        for code in sorted(e.expected_cause):
            if code not in signals:
                continue
            onset = pd.Timestamp(e.sensor_onsets.get(code, _onset(e)))
            static, adapt = signals[code]
            rows.append({"event": e.event_id, "code": code, "static": _first(static, onset),
                         "adaptive": _first(adapt, onset)})
    fa = {"static": 0, "adaptive": 0}
    years = 0.0
    for code, (static, adapt) in signals.items():
        fit = health.try_baseline(ad, code)
        onsets = [pd.Timestamp(e.sensor_onsets.get(code, _onset(e))) for e in ad.events
                  if e.category != "environmental" and code in e.expected_cause]
        start, end = fit.reference_end, min(onsets, default=static.index[-1])
        if end <= start:
            continue
        years += (end - start).days / 365.25
        for name, flag in (("static", static), ("adaptive", adapt)):
            fa[name] += sum(start < t < end for t in _episode_starts(flag))
    return {"rows": rows, "fa": fa, "sensor_years": years}


def _summ(rows: list[dict], key: str) -> tuple[int, int, float | None]:
    d = [r[key] for r in rows if r[key] is not None]
    return len(d), len(rows), (float(np.median(d)) if d else None)


def _fmt(v: float | None) -> str:
    return "-" if v is None else f"{v:.0f}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--types", nargs="*", default=list(ASSET_TYPES))
    ap.add_argument("--report", default=str(REPORT))
    args = ap.parse_args()
    t0 = time.perf_counter()
    data = {(typ, seed): generate(typ, seed)[0]
            for typ in args.types for seed in (DEV_SEED, *HELDOUT_SEEDS)}

    # 1. choose H on the development seed only
    grid_rows, choice = [], None
    for h in H_GRID:
        res = [evaluate(data[(typ, DEV_SEED)], h) for typ in args.types]
        rows = [r for x in res for r in x["rows"]]
        yrs = sum(x["sensor_years"] for x in res)
        fa = {k: sum(x["fa"][k] for x in res) / max(yrs, 1e-9) for k in res[0]["fa"]}
        n, tot, med = _summ(rows, "adaptive")
        grid_rows.append([h, f"{n}/{tot}", _fmt(med), f"{fa['adaptive']:.2f}",
                          f"{fa['static']:.2f}"])
        # the smallest H that detects as many incidents as the static rule without more false
        # alarms (H is not chosen on the delay of the detected ones only: a sensitive H already
        # in alarm at an onset detects *fewer* new episodes, so that would favour it unfairly)
        n_static = _summ(rows, "static")[0]
        if choice is None and n >= n_static and fa["adaptive"] <= fa["static"]:
            choice = (h, med)
    h = choice[0] if choice else max(H_GRID)

    # 2. evaluate every seed with that H
    out_rows, totals = [], []
    for seed in (DEV_SEED, *HELDOUT_SEEDS):
        label = f"{seed} (dev)" if seed == DEV_SEED else f"{seed} (held out)"
        res = {typ: evaluate(data[(typ, seed)], h) for typ in args.types}
        rows = [r for x in res.values() for r in x["rows"]]
        yrs = sum(x["sensor_years"] for x in res.values())
        line = [label]
        for k in ("static", "adaptive"):
            n, tot, med = _summ(rows, k)
            fa = sum(x["fa"][k] for x in res.values()) / max(yrs, 1e-9)
            line += [f"{n}/{tot}", _fmt(med), f"{fa:.2f}"]
        totals.append(line)
        for typ, x in res.items():
            for r in x["rows"]:
                out_rows.append([label, typ, r["event"], r["code"], _fmt(r["static"]),
                                 _fmt(r["adaptive"])])

    lines = ["# Adaptive early detection vs the health check", "",
             f"Generated by `python -m sensorsense.validation.adaptive` "
             f"({time.perf_counter() - t0:.0f} s). Synthetic assets only; see the module "
             "docstring for definitions. Detection = first flag within "
             f"{WITHIN_DAYS} days of the instrument's onset; delay in days.", "",
             "## Choice of the CUSUM threshold H (development seed 7 only)", "",
             *_table(["H", "adaptive detected", "median delay d", "adaptive FA / sensor-yr",
                      "static FA / sensor-yr"], grid_rows), "",
             f"**Chosen H = {h:g}**: the smallest H that detects as many incidents as the "
             "static rule on seed 7 with a false-alarm rate no worse than its (the largest "
             "grid value if none qualifies). "
             f"The code default is `adaptive.H = {adaptive.H:g}`.", "",
             "## Totals with the chosen H", "",
             *_table(["seed", "static det.", "static median d", "static FA/sy",
                      "adaptive det.", "adaptive median d", "adaptive FA/sy"], totals), "",
             "## Per instrument", "",
             *_table(["seed", "asset", "event", "instrument", "static d", "adaptive d"],
                     out_rows), "",
             "## Caveats", "",
             "- Synthetic scenarios only; the incidents and the detector were not designed "
             "together, but H was chosen on seed 7.",
             "- The adaptive signal is reported next to the health status and never changes "
             "it; RCA, behaviour and the main analytics report are unaffected.",
             "- False alarms count episodes in clean periods; a long single episode counts "
             "once."]
    Path(args.report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:40]))


if __name__ == "__main__":
    main()
