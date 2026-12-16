"""Design envelopes, TARP plans and TARP ground truth for the synthetic assets (v0.6 Phase 2).

Everything here is pure (no I/O, no randomness) and is the scenario's *reference
implementation* of TARP trigger evaluation (tarp-escalation skill). The truth it produces is
what ``analytics/tarp.py`` is validated against (+-1 day), so the semantics are spelt out:

Readings
    A trigger is evaluated at every reading time ``t_k`` of the instrument (hourly instruments:
    every hour; a sparse instrument such as a traversing inclinometer: every survey).

Value trigger (basis ``reading``)
    ``value(t_k) >= threshold`` (or ``<=``).

Value trigger (basis ``envelope_margin``)
    margin(t_k) = min(upper - value, value - lower) with the envelope linearly interpolated at
    x = t_k (basis "time") or at x = load driver value at t_k (basis "load"); negative = outside.
    Outside the envelope's x-range the margin is undefined ("not covered") and the condition
    is False (no extrapolation). Condition: ``margin <= threshold`` (thresholds are negative:
    "outside by at least |threshold|").

Rate trigger
    Least-squares slope (units per day) of value against time over the readings with
    ``t_k - window <= t <= t_k`` (both ends inclusive). Defined only once the window is fully
    covered (``t_k - window >= t_0``) and holds at least 3 readings; otherwise False.
    Condition: ``slope >= threshold`` (or ``<=``).

Persistence (hours)
    A trigger *holds with persistence* at ``t_k`` when its condition is True at every reading
    from the start of the current True run ``t_s`` up to ``t_k`` and ``t_k - t_s >= P``.
    P = 0 means the first True reading.

Level
    ``target(t_k)`` = highest rank whose any trigger holds with persistence (0 = base level).
    Escalation: when ``target > level`` the level jumps to ``target`` (levels may be skipped:
    one crossing from -> to). De-escalation (hysteresis): from level L only once no trigger of
    any level >= L has had its raw condition True for at least ``P_L`` hours (``P_L`` = the
    largest persistence of L's triggers; again measured from the start of the clear run, at
    least one reading), then the level becomes ``target(t_k)``.

Crossing
    ``{"at", "from_level", "to_level", "event_id", "trigger", "value"}``; ``at`` is the reading
    time at which the change happens.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..contracts.domain import GroundTruthEvent

DEFAULT_LEVELS = ("Green", "Amber", "Red", "Black")
DAY = pd.Timedelta(days=1)


# =========================================================================== evaluation
def _secs(times) -> np.ndarray:
    """Epoch seconds, independent of the index resolution (ns / us / s)."""
    return np.asarray(pd.DatetimeIndex(times).as_unit("ns").asi8, dtype=float) / 1e9


def _days(times: pd.DatetimeIndex) -> np.ndarray:
    t = pd.DatetimeIndex(times)
    return np.asarray((t - t[0]) / DAY, dtype=float) if len(t) else np.zeros(0)


def ls_rate(times: pd.DatetimeIndex, values: np.ndarray, window_days: float) -> np.ndarray:
    """Least-squares slope (units/day) over ``[t - window, t]`` at every reading (NaN where the
    window is not fully covered or holds fewer than 3 readings)."""
    t = _days(times)
    y = np.asarray(values, dtype=float)
    n = len(t)
    out = np.full(n, np.nan)
    if n < 3:
        return out
    yc = y - np.nanmean(y)
    tc = t - t.mean()
    z = lambda a: np.concatenate([[0.0], np.cumsum(a)])  # noqa: E731
    c1, ct, ct2, cy, cty = z(np.ones(n)), z(tc), z(tc * tc), z(yc), z(tc * yc)
    lo = np.searchsorted(t, t - window_days - 1e-9, side="left")
    hi = np.arange(n) + 1
    m = c1[hi] - c1[lo]
    st, st2 = ct[hi] - ct[lo], ct2[hi] - ct2[lo]
    sy, sty = cy[hi] - cy[lo], cty[hi] - cty[lo]
    den = m * st2 - st * st
    ok = (t - window_days >= -1e-9) & (m >= 3) & (den > 0)
    out[ok] = (m[ok] * sty[ok] - st[ok] * sy[ok]) / den[ok]
    return out


def run_start_days(cond: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Time (days) at which the current True run started (NaN where ``cond`` is False)."""
    cond = np.asarray(cond, dtype=bool)
    idx = np.arange(len(cond))
    starts = cond & ~np.concatenate([[False], cond[:-1]])
    first = np.maximum.accumulate(np.where(starts, idx, 0))
    return np.where(cond, t[first], np.nan)


def persisted(cond: np.ndarray, t: np.ndarray, hours: float) -> np.ndarray:
    start = run_start_days(cond, t)
    with np.errstate(invalid="ignore"):
        return np.asarray(cond, dtype=bool) & (t - start >= hours / 24.0 - 1e-9)


def envelope_margin(envelope: dict, times: pd.DatetimeIndex, values: np.ndarray,
                    load: np.ndarray | None = None) -> np.ndarray:
    """min(upper - value, value - lower) with linear interpolation; NaN = not covered."""
    pts = sorted(envelope["points"], key=lambda p: _x(p["x"]))
    xs = np.array([_x(p["x"]) for p in pts])
    if envelope["basis"] == "time":
        x = _secs(times)
    else:
        if load is None:
            raise ValueError("a load envelope needs the load driver values")
        x = np.asarray(load, dtype=float)
    lower = np.interp(x, xs, [p["lower"] for p in pts])
    upper = np.interp(x, xs, [p["upper"] for p in pts])
    v = np.asarray(values, dtype=float)
    out = np.minimum(upper - v, v - lower)
    covered = (x >= xs[0]) & (x <= xs[-1])
    return np.where(covered, out, np.nan)


def _x(x) -> float:
    if isinstance(x, (pd.Timestamp, np.datetime64)) or hasattr(x, "isoformat"):
        return float(pd.Timestamp(x).as_unit("ns").value) / 1e9
    return float(x)


def trigger_condition(trigger: dict, times: pd.DatetimeIndex, values: np.ndarray,
                      envelope: dict | None = None, load: np.ndarray | None = None
                      ) -> np.ndarray:
    """Raw (un-persisted) condition of one trigger at every reading."""
    if trigger["kind"] == "rate":
        x = ls_rate(times, values, float(trigger["window_days"]))
    elif trigger.get("basis", "reading") == "envelope_margin":
        if envelope is None:
            return np.zeros(len(values), dtype=bool)
        x = envelope_margin(envelope, times, values, load)
    else:
        x = np.asarray(values, dtype=float)
    thr = float(trigger["threshold"])
    with np.errstate(invalid="ignore"):
        cond = x >= thr if trigger["operator"] == ">=" else x <= thr
    return cond & ~np.isnan(x)


def trigger_label(trigger: dict, unit: str = "") -> str:
    u = f" {unit}" if unit else ""
    if trigger["kind"] == "rate":
        what = f"rate {trigger['operator']} {trigger['threshold']:g}{u}/day over " \
               f"{trigger['window_days']:g} d"
    elif trigger.get("basis", "reading") == "envelope_margin":
        what = f"envelope margin {trigger['operator']} {trigger['threshold']:g}{u}"
    else:
        what = f"reading {trigger['operator']} {trigger['threshold']:g}{u}"
    p = float(trigger.get("persistence_hours", 0) or 0)
    return what + (f" for {p:g} h" if p else "")


def evaluate_plan(plan: dict, times: pd.DatetimeIndex, values: np.ndarray,
                  envelope: dict | None = None, load: np.ndarray | None = None,
                  unit: str = "") -> tuple[np.ndarray, list[dict]]:
    """Level rank at every reading and the crossings (see the module docstring)."""
    times = pd.DatetimeIndex(times)
    values = np.asarray(values, dtype=float)
    t = _days(times)
    n = len(t)
    levels = sorted(plan["levels"], key=lambda lv: lv["rank"])
    ranks = [int(lv["rank"]) for lv in levels]
    names = {int(lv["rank"]): lv["name"] for lv in levels}
    base = ranks[0]
    target = np.full(n, base, dtype=int)
    which = np.full(n, -1, dtype=int)
    raw_by_rank: dict[int, np.ndarray] = {}
    pers_by_rank: dict[int, float] = {}
    labels: list[str] = []
    for lv in levels:
        r = int(lv["rank"])
        raw = np.zeros(n, dtype=bool)
        for trig in lv.get("triggers", []):
            cond = trigger_condition(trig, times, values, envelope, load)
            raw |= cond
            held = persisted(cond, t, float(trig.get("persistence_hours", 0) or 0))
            upd = held & (r > target)
            target[upd] = r
            which[upd] = len(labels)
            labels.append(f"{lv['name']}: {trigger_label(trig, unit)}")
        raw_by_rank[r] = raw
        pers_by_rank[r] = max([float(tr.get("persistence_hours", 0) or 0)
                               for tr in lv.get("triggers", [])] or [0.0])
    # clear_ok[r]: no raw condition of any level >= r for at least P_r hours
    clear_ok: dict[int, np.ndarray] = {}
    for r in ranks:
        any_ge = np.zeros(n, dtype=bool)
        for r2 in ranks:
            if r2 >= r:
                any_ge |= raw_by_rank[r2]
        clear_ok[r] = persisted(~any_ge, t, pers_by_rank[r])

    level = np.full(n, base, dtype=int)
    crossings: list[dict] = []
    cur, k = base, 0
    while k < n:
        up = target[k:] > cur
        down = (target[k:] < cur) & clear_ok[cur][k:] if cur != base else np.zeros(0, bool)
        nxt = []
        if up.any():
            nxt.append(int(np.argmax(up)))
        if down.any():
            nxt.append(int(np.argmax(down)))
        if not nxt:
            level[k:] = cur
            break
        j = k + min(nxt)
        level[k:j] = cur
        new = int(target[j])
        label = labels[which[j]] if new > cur and which[j] >= 0 else \
            f"{names[cur]}: cleared for {pers_by_rank[cur]:g} h"
        crossings.append({"at": times[j], "from_level": names[cur], "to_level": names[new],
                          "trigger": label, "value": round(float(values[j]), 4)})
        cur = new
        level[j] = cur
        k = j + 1
    return level, crossings


# =========================================================================== design
@dataclass(frozen=True)
class LevelRule:
    """How one level's triggers are set from the design case (engineering units)."""

    margin: float | None = None          # value trigger: beyond the design-case extreme
    value: float | None = None           # value trigger at a fixed design level (alert level)
    persistence_h: float = 6.0
    basis: str = "reading"               # or "envelope_margin" (margin = outside by >= margin)
    rate: float | None = None            # rate trigger (units/day, adverse direction)
    rate_window_days: float = 7.0
    rate_persistence_h: float = 24.0
    actions: tuple[str, ...] = ()
    role: str = ""
    response_time_h: float | None = None
    escalation: tuple[str, ...] = ()


@dataclass(frozen=True)
class TarpSpec:
    """TARP plan + design envelope for one instrument (scenario-side design data)."""

    code: str
    direction: str                       # adverse direction: "up" or "down"
    step: float                          # thresholds are rounded outward to this step
    amber: LevelRule
    red: LevelRule
    black: LevelRule | None = None
    envelope: str = "time"               # "time" or "load"
    load_driver: str | None = None
    band_min: float = 0.0                # minimum envelope half-width
    smooth_days: float = 7.0             # time envelope: centred moving mean of the design case
    rate_step: float = 0.05
    green_actions: tuple[str, ...] = ("Routine monitoring at the normal frequency; "
                                      "monthly data review.",)
    green_role: str = "Monitoring technician"
    control: bool = False                # negative control (no incident on this instrument)
    note: str = ""


@dataclass
class TarpBundle:
    design_envelopes: dict[str, dict] = field(default_factory=dict)
    tarp_plans: dict[str, dict] = field(default_factory=dict)
    tarp_truth: dict[str, list[dict]] = field(default_factory=dict)
    design_case_crossings: dict[str, list[dict]] = field(default_factory=dict)


def _round_out(x: float, step: float, up: bool) -> float:
    q = x / step
    q = math.ceil(q - 1e-9) if up else math.floor(q + 1e-9)
    return round(q * step, 6)


def time_envelope(times: pd.DatetimeIndex, design: np.ndarray, smooth_days: float,
                  band_min: float, source: str) -> dict:
    """Expected = centred moving mean of the design case at daily points; band = the larger of
    ``band_min`` and 1.1 x the largest deviation of the design case from the interpolated
    expected curve (so the design case, storm included, lies inside by construction)."""
    s = pd.Series(np.asarray(design, dtype=float), index=pd.DatetimeIndex(times))
    secs = _secs(s.index)
    step_h = max(1.0, float(np.median(np.diff(secs))) / 3600.0) if len(s) > 1 else 1.0
    win = max(1, int(round(smooth_days * 24 / step_h)))
    smooth = s.rolling(win, center=True, min_periods=1).mean()
    days = pd.date_range(s.index[0].ceil("D"), s.index[-1].floor("D"), freq="D")
    if len(days) < 2:
        days = pd.DatetimeIndex([s.index[0], s.index[-1]])
    expected = np.interp(_secs(days), secs, smooth.to_numpy())
    inside = (s.index >= days[0]) & (s.index <= days[-1])
    curve = np.interp(secs[inside], _secs(days), expected)
    dev = float(np.max(np.abs(s.to_numpy()[inside] - curve))) if inside.any() else 0.0
    band = max(band_min, 1.1 * dev)
    return {"basis": "time", "load_driver": None, "source": source,
            "points": [{"x": ts, "expected": round(float(e), 4),
                        "lower": round(float(e) - band, 4), "upper": round(float(e) + band, 4)}
                       for ts, e in zip(days, expected, strict=True)]}


def load_envelope(load: np.ndarray, design: np.ndarray, reference: np.ndarray,
                  driver: str, band_min: float, step: float, source: str) -> dict:
    """Expected = linear transfer fitted to the design case on the reference period (the
    steady-state head ratio a seepage FEM gives); band = the larger of ``band_min`` and 1.1 x
    the largest residual over the whole design case; points every ``step`` driver units across
    the design-case load range +- 1 step."""
    load = np.asarray(load, dtype=float)
    design = np.asarray(design, dtype=float)
    slope, icept = np.polyfit(load[reference], design[reference], 1)
    resid = design - (icept + slope * load)
    band = max(band_min, 1.1 * float(np.max(np.abs(resid))))
    lo = math.floor(load.min() / step) * step - step
    hi = math.ceil(load.max() / step) * step + step
    xs = np.arange(lo, hi + step / 2, step)
    return {"basis": "load", "load_driver": driver, "source": source,
            "points": [{"x": round(float(x), 4), "expected": round(icept + slope * x, 4),
                        "lower": round(icept + slope * x - band, 4),
                        "upper": round(icept + slope * x + band, 4)} for x in xs]}


def build_plan(spec: TarpSpec, times: pd.DatetimeIndex, design: np.ndarray,
               envelope: dict, load: np.ndarray | None, unit: str) -> dict:
    """TARP plan with thresholds derived from the design case (see ``LevelRule``)."""
    up = spec.direction == "up"
    op = ">=" if up else "<="
    design = np.asarray(design, dtype=float)
    extreme = float(np.nanmax(design) if up else np.nanmin(design))
    levels = [{"name": "Green", "rank": 0, "triggers": [],
               "required_actions": list(spec.green_actions),
               "responsible_role": spec.green_role, "response_time_h": None,
               "escalation_chain": []}]
    prev_val: float | None = None
    rules = [("Amber", spec.amber), ("Red", spec.red)]
    if spec.black is not None:
        rules.append(("Black", spec.black))
    for rank, (name, rule) in enumerate(rules, start=1):
        triggers = []
        if rule.margin is not None:
            if rule.basis == "envelope_margin":
                thr = -abs(rule.margin)
                triggers.append({"kind": "value", "basis": "envelope_margin", "operator": "<=",
                                 "threshold": thr, "window_days": None,
                                 "persistence_hours": rule.persistence_h})
            else:
                thr = _round_out(extreme + (rule.margin if up else -rule.margin), spec.step, up)
        if rule.value is not None:
            thr = float(rule.value)
            if thr <= extreme if up else thr >= extreme:
                raise ValueError(f"{spec.code}: {name} design level {thr} is inside the "
                                 f"design-case response (extreme {extreme:.3f})")
        if rule.value is not None or (rule.margin is not None and rule.basis == "reading"):
            if prev_val is not None and (thr <= prev_val if up else thr >= prev_val):
                raise ValueError(f"{spec.code}: {name} threshold not beyond the previous")
            prev_val = thr
            triggers.append({"kind": "value", "basis": "reading", "operator": op,
                             "threshold": thr, "window_days": None,
                             "persistence_hours": rule.persistence_h})
        if rule.rate is not None:
            rates = ls_rate(times, design, rule.rate_window_days)
            worst = float(np.nanmax(rates) if up else -np.nanmin(rates)) \
                if np.isfinite(rates).any() else 0.0
            thr = _round_out(max(rule.rate, 1.5 * max(worst, 0.0)), spec.rate_step, True)
            triggers.append({"kind": "rate", "basis": "reading", "operator": op,
                             "threshold": thr if up else -thr,
                             "window_days": rule.rate_window_days,
                             "persistence_hours": rule.rate_persistence_h})
        levels.append({"name": name, "rank": rank, "triggers": triggers,
                       "required_actions": list(rule.actions),
                       "responsible_role": rule.role,
                       "response_time_h": rule.response_time_h,
                       "escalation_chain": list(rule.escalation)})
    src = (f"Scenario design TARP for {spec.code}: thresholds beyond the design-case response "
           f"(no-defect model incl. the extreme storm), rounded outward to {spec.step:g} "
           f"{unit}; rates >= 1.5 x the design-case maximum.")
    return {"levels": levels, "source": src[:300]}


def attribute(code: str, at: pd.Timestamp, events: list[GroundTruthEvent],
              caused: bool = False) -> str | None:
    """The structural incident behind a crossing: the event listing ``code`` with the latest
    onset at or before ``at``; failing that, when the true signal differs from the design case
    at ``at`` (``caused``), the latest structural event started by then - an incident acting
    through a load (e.g. a pump failure raising heads it does not list)."""
    best, best_on = None, None
    for ev in events:
        on = ev.sensor_onsets.get(code)
        if ev.category == "structural" and on is not None and on <= at:
            if best_on is None or on > best_on:
                best, best_on = ev.event_id, on
    if best is None and caused:
        started = [ev for ev in events if ev.category == "structural" and ev.start <= at]
        if started:
            best = max(started, key=lambda ev: ev.start).event_id
    return best


def build_bundle(specs: list[TarpSpec], times: dict[str, pd.DatetimeIndex],
                 true: dict[str, np.ndarray], design: dict[str, np.ndarray],
                 loads: dict[str, np.ndarray], reference: np.ndarray | None,
                 units: dict[str, str], events: list[GroundTruthEvent],
                 asset_label: str, load_steps: dict[str, float] | None = None,
                 design_loads: dict[str, np.ndarray] | None = None) -> TarpBundle:
    """Envelopes, plans and truth for every spec.

    ``times[code]``: reading times of the instrument; ``true``/``design``: values at those
    times (with / without the structural incidents); ``loads[driver]``: noise-free driver at
    the HOURLY index of the asset (used for load envelopes; ``reference`` is a bool mask on
    that index; ``design_loads``: the same in the design case); for load envelopes the
    instrument must be hourly."""
    design_loads = design_loads if design_loads is not None else loads
    out = TarpBundle()
    for spec in specs:
        code, unit, ts = spec.code, units.get(spec.code, ""), times[spec.code]
        if spec.envelope == "load":
            drv = spec.load_driver or "water_level"
            src = (f"{asset_label}: design seepage model of {code}, linear head transfer vs "
                   f"{drv} fitted on the first year of the no-defect response; band covers the "
                   f"transient lag and the extreme storm (scenario design data)")
            env = load_envelope(design_loads[drv], design[code], reference, drv,
                                spec.band_min, (load_steps or {}).get(drv, 0.5), src[:300])
            load, d_load = loads[drv], design_loads[drv]
        else:
            src = (f"{asset_label}: design prediction for {code} - {spec.smooth_days:g}-day "
                   f"mean of the no-defect response (construction stages, season, creep); "
                   f"band covers the extreme storm (scenario design data)")
            env = time_envelope(ts, design[code], spec.smooth_days, spec.band_min, src[:300])
            load = d_load = None
        plan = build_plan(spec, ts, design[code], env, d_load, unit)
        _, design_x = evaluate_plan(plan, ts, design[code], env, d_load, unit)
        _, crossings = evaluate_plan(plan, ts, true[code], env, load, unit)
        for c in crossings:
            k = int(ts.get_loc(c["at"]))
            caused = abs(float(true[code][k]) - float(design[code][k])) > 1e-9
            c["event_id"] = attribute(code, c["at"], events, caused)
        out.design_envelopes[code] = env
        out.tarp_plans[code] = plan
        out.tarp_truth[code] = [{"at": c["at"], "from_level": c["from_level"],
                                 "to_level": c["to_level"], "event_id": c["event_id"],
                                 "trigger": c["trigger"], "value": c["value"]}
                                for c in crossings]
        out.design_case_crossings[code] = design_x
    return out
