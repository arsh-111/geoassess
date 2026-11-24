"""Validate the analytics on every asset type against the scenario ground truth and write a
markdown report (eval/analytics_report.md).

    PYTHONPATH=src python -m sensorsense.validation                 # all types, all seeds
    PYTHONPATH=src python -m sensorsense.validation --quick         # dev seed only, no CQR
    PYTHONPATH=src python -m sensorsense.validation --types dam mine

Assets come from ``sensorsense.scenario.registry`` (``get_template(t).generate``); the
analytics run on an ``AssetData`` built straight from the generated asset (no database).
Seed 7 is the development seed (rules were tuned while looking at it); the other seeds replay
the same incidents with different weather and noise and were only evaluated.

Per asset type the report gives:
    lag accuracy    estimated vs true lag (``GeneratedAsset.true_lag_hours``), tolerance one
                    analysis step or 25 %; abstentions (methods disagree) counted separately
    RCA accuracy    top hypothesis vs the injected ground truth for every response instrument
    false alarms    unaffected instruments not reported OK
    CQR coverage    empirical coverage of 90 % adaptive conformal intervals on held-out data
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np

from .analytics import changepoint, conformal, health, lag, rca
from .analytics.accessor import AssetData
from .contracts.catalog import ASSET_TYPES

DEV_SEED = 7
HELDOUT_SEEDS = (11, 23)
REPORT = Path(__file__).resolve().parents[2] / "eval" / "analytics_report.md"
MAX_LAG_PAIRS = 8          # per asset type (lag analysis is the slowest section)
CQR_SENSORS = 2            # per asset type


def generate(asset_type: str, seed: int) -> tuple[AssetData, object]:
    from .scenario.registry import get_template

    gen = get_template(asset_type).generate(name=f"validation {asset_type}", origin=None,
                                            seed=seed)
    return AssetData.from_generated(gen, f"{asset_type}-{seed}"), gen


def _table(header: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header),
            *["| " + " | ".join(str(c) for c in r) + " |" for r in rows]]


def expected_causes(ad: AssetData) -> dict[str, str]:
    return {c: h for e in ad.events for c, h in e.expected_cause.items()}


# --------------------------------------------------------------------------- sections
def lag_eval(ad: AssetData, gen) -> dict:
    affected = set(expected_causes(ad))
    pairs = [(c, d) for (c, d) in sorted(gen.true_lag_hours)
             if ad.has(c) and d in ad.driver_sensors and c not in affected]
    rows, correct, abstained, wrong = [], 0, 0, 0
    for code, drv in pairs[:MAX_LAG_PAIRS]:
        truth = gen.true_lag_hours[(code, drv)]
        step = lag.SETTINGS[drv].step_hours
        try:
            res = lag.analyze_lag(ad, code, drv)
        except ValueError as exc:
            rows.append([code, drv, f"{truth:.0f}", "-", "-", f"error: {exc}"])
            continue
        est = res["lag_hours"]
        if est is None:
            verdict, abstained = "abstained", abstained + 1
        elif abs(est - truth) <= max(step, 0.25 * truth):
            verdict, correct = "correct", correct + 1
        else:
            verdict, wrong = "WRONG", wrong + 1
        rows.append([code, drv, f"{truth:.0f}", "-" if est is None else f"{est:.0f}",
                     res["agreement"], verdict])
    return {"rows": rows, "correct": correct, "abstained": abstained, "wrong": wrong,
            "scored": len(rows)}


def rca_eval(ad: AssetData) -> dict:
    truth = expected_causes(ad)
    hits, misses, false_alarms = 0, [], []
    codes = ad.list_codes(include_drivers=False)
    for code in codes:
        exp = truth.get(code, "normal_load_response")
        try:
            got = rca.analyze_root_cause(ad, code)["most_likely"]
        except ValueError:
            got = "n/a"
        hits += got == exp
        if got != exp:
            misses.append(f"{code}: {got} (expected {exp})")
        if code not in truth and health.assess(ad, code)["status"] != "OK":
            false_alarms.append(code)
    return {"hits": hits, "n": len(codes), "misses": misses, "false_alarms": false_alarms}


def cqr_eval(ad: AssetData) -> list[list]:
    rows = []
    affected = set(expected_causes(ad))
    codes = [c for c in ad.list_codes(include_drivers=False) if c not in affected]
    for code in codes[:CQR_SENSORS]:
        r = conformal.evaluate_cqr(ad, code)
        rows.append([code, r["quantile_regression"]["coverage"], r["cqr"]["coverage"],
                     r["cqr_adaptive"]["coverage"], r["cqr_adaptive"]["mean_width"]])
    return rows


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
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="dev seed only, skip CQR")
    parser.add_argument("--types", nargs="*", default=list(ASSET_TYPES))
    parser.add_argument("--report", default=str(REPORT))
    args = parser.parse_args()
    seeds = (DEV_SEED,) if args.quick else (DEV_SEED, *HELDOUT_SEEDS)

    summary, sections = [], []
    for typ in args.types:
        t0 = time.perf_counter()
        lines = [f"## {typ}", ""]
        rca_rows = []
        for seed in seeds:
            ad, gen = generate(typ, seed)
            r = rca_eval(ad)
            label = f"{seed} (dev)" if seed == DEV_SEED else f"{seed} (held out)"
            rca_rows.append([label, f"{r['hits']}/{r['n']}", len(r["false_alarms"]),
                             ", ".join(r["false_alarms"]) or "-",
                             "; ".join(r["misses"]) or "-"])
            if seed == DEV_SEED:
                dev_ad, dev_gen, dev_rca = ad, gen, r
        lg = lag_eval(dev_ad, dev_gen)
        cqr_rows = [] if args.quick else cqr_eval(dev_ad)
        cover = np.mean([row[3] for row in cqr_rows]) if cqr_rows else None
        lines += ["### Root cause analysis", "",
                  "Top hypothesis vs injected ground truth for every response instrument. "
                  "False alarm = an unaffected instrument not reported OK.", "",
                  *_table(["seed", "RCA correct", "false alarms", "which", "misses"], rca_rows),
                  "", "### Lag (development seed, unaffected instruments)", "",
                  *_table(["sensor", "driver", "true h", "estimate h", "agree", "verdict"],
                          lg["rows"]), "",
                  f"**{lg['correct']}/{lg['scored']} correct, {lg['abstained']} abstained, "
                  f"{lg['wrong']} wrong.**", ""]
        if cqr_rows:
            lines += ["### Forecast intervals (target 90 %)", "",
                      *_table(["sensor", "quantile regression", "split CQR", "CQR + adaptive",
                               "adaptive width"], cqr_rows), ""]
        sections += lines
        summary.append([typ, f"{lg['correct']}/{lg['scored']} ({lg['abstained']} abst.)",
                        f"{dev_rca['hits']}/{dev_rca['n']}",
                        " / ".join(r[1] for r in rca_rows[1:]) or "-",
                        len(dev_rca["false_alarms"]),
                        "-" if cover is None else f"{cover:.3f}",
                        f"{time.perf_counter() - t0:.0f}"])
        print(f"{typ}: done in {time.perf_counter() - t0:.0f}s", flush=True)

    out = ["# Analytics validation report", "",
           "Generated by `python -m sensorsense.validation` from the scenario registry "
           "(2 years hourly per asset, injected incidents = ground truth).", "",
           "## Summary (development seed 7 unless stated)", "",
           *_table(["asset type", "lag correct", "RCA correct", "RCA held-out seeds",
                    "false alarms", "CQR adaptive coverage", "runtime s"], summary), "",
           *sections, *pelt_section()]
    Path(args.report).write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(out[:12 + len(summary)]))


if __name__ == "__main__":
    main()
