"""Validate every analytic against the synthetic ground truth and write a markdown report.

    PYTHONPATH=src python -m sensorsense.validation                 # -> eval/analytics_report.md
    PYTHONPATH=src python -m sensorsense.validation --quick         # skip the slow sections

Seed 7 is the development scenario (thresholds and RCA rules were built while looking at it).
The other seeds replay the same incidents with different weather and noise and were only
evaluated, never tuned on, so they show whether the methods generalise.
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

import numpy as np

from . import data, tools
from .analytics import changepoint, conformal, health, lag, rca
from .scenario import simulate
from .scenario.sensors import SENSORS, effective_lag_hours

DEV_SEED = 7
HELDOUT_SEEDS = (11, 23, 42)
REPORT = Path(__file__).resolve().parents[2] / "eval" / "analytics_report.md"


def use_seed(seed: int) -> None:
    """Switch the process to another scenario realisation and drop every cache."""
    os.environ["SENSORSENSE_SEED"] = str(seed)
    simulate.get_scenario.cache_clear()
    data.get_series.cache_clear()
    health.get_baseline.cache_clear()
    for cached in (tools._lag_cached, tools._hysteresis_cached, tools._forecast_cached,
                   tools._rca_cached):
        cached.cache_clear()


def _table(header: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header),
            *["| " + " | ".join(str(c) for c in r) + " |" for r in rows]]


# --------------------------------------------------------------------------- sections
def lag_section() -> tuple[list[str], dict]:
    rows, scored, correct, inconclusive, wrong = [], 0, 0, 0, 0
    for sid in data.list_sensor_ids(include_drivers=False):
        for drv in data.drivers_of(sid):
            resp = getattr(SENSORS[sid], drv)
            step = lag.SETTINGS[drv].step_hours
            truth = effective_lag_hours(resp, step)
            res = lag.analyze_lag(sid, drv)
            est = res["lag_hours"]
            if resp.play_width:
                verdict = "not scored (hysteretic)"
            else:
                scored += 1
                if est is None:
                    verdict, inconclusive = "inconclusive", inconclusive + 1
                elif abs(est - truth) <= max(step, 0.25 * truth):
                    verdict, correct = "correct", correct + 1
                else:
                    verdict, wrong = "WRONG", wrong + 1
            methods = ", ".join(f"{m} {v['lag_hours']:.0f}" for m, v in res["methods"].items())
            rows.append([sid, drv, resp.delay_h, f"{truth:.0f}",
                         "-" if est is None else f"{est:.0f}", res["agreement"], verdict,
                         methods])
    lines = ["## Lag analysis", "",
             "Ground truth is the delay of each instrument's response kernel, expressed at the "
             "analysis resolution (the peak of the binned kernel). Tolerance: one step or 25 %.",
             "", *_table(["sensor", "driver", "true delay h", "truth @ resolution", "estimate",
                          "agree", "verdict", "per method (h)"], rows), "",
             f"**{correct}/{scored} correct, {inconclusive} inconclusive (abstained), "
             f"{wrong} wrong.**", ""]
    return lines, {"lag_correct": correct, "lag_scored": scored, "lag_wrong": wrong}


def changepoint_section() -> list[str]:
    rng = np.random.default_rng(0)
    rows = []
    for n in (2000, 8000, 16000):
        x = np.concatenate([rng.normal(rng.normal(0, 3), 1, 400) for _ in range(n // 400)])
        pen = changepoint.bic_penalty(x, 2.0)
        t0 = time.perf_counter()
        a = changepoint.pelt(x, pen, 5)
        t_pelt = time.perf_counter() - t0
        t0 = time.perf_counter()
        b = changepoint.optimal_partitioning(x, pen, 5)
        t_op = time.perf_counter() - t0
        rows.append([n, "yes" if a == b else "NO", f"{t_pelt:.2f}", f"{t_op:.2f}",
                     f"{t_op / t_pelt:.1f}x"])
    pz05 = tools.detect_changepoints("PZ-05")["changepoints"]
    return ["## Changepoints (PELT)", "",
            *_table(["n", "same as exact OP", "PELT s", "exact OP s", "speed-up"], rows), "",
            "PELT is exact (identical segmentation to optimal partitioning). The speed-up here is "
            "modest because both are numpy-vectorised Python; per-step interpreter overhead "
            "dominates at these sizes.", "",
            f"PZ-05 calibration step (true 2026-08-25 10:00) found at: "
            f"{', '.join(c[:10] for c in pz05) or 'not found'}", ""]


def conformal_section(sensors: list[str]) -> list[str]:
    rows = []
    for sid in sensors:
        r = conformal.evaluate_cqr(sid)
        rows.append([sid, r["quantile_regression"]["coverage"], r["cqr"]["coverage"],
                     r["cqr_adaptive"]["coverage"], r["cqr_adaptive"]["mean_width"]])
    mean = np.mean([r[3] for r in rows])
    return ["## Forecast intervals (target 90 %)", "",
            "Chronological split: train 60 %, calibrate 20 %, test 20 % (the test period "
            "contains the monsoon, the extreme storm and the drain blockage).", "",
            *_table(["sensor", "quantile regression", "split CQR", "CQR + adaptive",
                     "adaptive width"], rows), "",
            f"**Mean adaptive coverage {mean:.3f}.** Split CQR under-covers because the test "
            "period is not exchangeable with the calibration period; adaptive conformal "
            "inference restores coverage at the cost of wider intervals.", ""]


def rca_section(seeds: tuple[int, ...]) -> tuple[list[str], dict]:
    rows, totals = [], {}
    for seed in seeds:
        use_seed(seed)
        truth = {s: h for e in simulate.get_scenario().events for s, h in e.expected_cause.items()}
        hits, false_alarms, misses = 0, [], []
        sensors = data.list_sensor_ids(include_drivers=False)
        for sid in sensors:
            expected = truth.get(sid, "normal_load_response")
            got = rca.analyze_root_cause(sid)["most_likely"]
            hits += got == expected
            if got != expected:
                misses.append(f"{sid}: {got} (expected {expected})")
            if sid not in truth and health.assess(sid)["status"] != "OK":
                false_alarms.append(sid)
        label = f"{seed} (development)" if seed == DEV_SEED else f"{seed} (held out)"
        rows.append([label, f"{hits}/{len(sensors)}", len(false_alarms),
                     "; ".join(misses) or "-"])
        totals[seed] = hits / len(sensors)
    use_seed(DEV_SEED)
    return ["## Root cause analysis", "",
            "Top-ranked hypothesis vs the injected ground truth, for every response instrument. "
            "False alarm = an unaffected instrument not reported OK.", "",
            *_table(["seed", "correct", "false alarms", "misses"], rows), ""], totals


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="skip CQR and held-out seeds")
    parser.add_argument("--report", default=str(REPORT))
    args = parser.parse_args()

    use_seed(DEV_SEED)
    lines = ["# Analytics validation report", "",
             "Generated by `python -m sensorsense.validation` on the synthetic dam scenario "
             "(2 years, hourly, 15 instruments, 6 injected incidents).", ""]
    lag_lines, _ = lag_section()
    lines += lag_lines + changepoint_section()
    if not args.quick:
        lines += conformal_section(data.list_sensor_ids(include_drivers=False))
    rca_lines, _ = rca_section((DEV_SEED,) if args.quick else (DEV_SEED, *HELDOUT_SEEDS))
    lines += rca_lines
    Path(args.report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
