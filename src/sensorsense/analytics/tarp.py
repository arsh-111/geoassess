"""Design envelopes and TARP (Trigger Action Response Plan) evaluation (v0.6 Phase 2).

Pure functions, no I/O. SensorSense reports two independent signals per instrument and never
merges them:

* the **statistical signal**: the residual / changepoint health of ``health.assess``
  (OK / WATCH / ALERT / UNKNOWN), unchanged by anything in this module;
* the **design signal**: where the reading sits in its design envelope and which TARP level
  (Green < Amber < Red < Black, or a custom ordered list) its plan puts it at.

Envelope
    Expected value and band (``lower``, ``upper``) as a function of time (basis ``time``) or of
    a driver value (basis ``load``). Linear interpolation between points; outside the x-range
    the envelope is "not covered" (no extrapolation). ``margin`` = distance to the nearest bound
    in engineering units, positive inside and negative outside; ``margin_frac`` = margin as a
    fraction of the band half-width.

TARP evaluation over a series (each reading is one evaluation instant)
    value trigger   basis ``reading`` (the reading) or ``envelope_margin`` (the margin above)
                    compared with ``>=`` / ``<=`` threshold; "not covered" never fires.
    rate trigger    least-squares slope (units/day) of the readings in ``[t - window_days, t]``;
                    defined once the record covers the whole window, with >= 3 readings
                    spanning at least half of it.
    tof trigger     predicted days to failure by inverse velocity (``tof.rolling_tof``) over
                    ``window_days``, normally with ``<=``; NaN (no prediction) never fires.
    persistence     a condition counts only once it has held at every reading for
                    ``persistence_hours`` (0 = immediately).
    level           the highest level any of whose triggers holds with persistence.
    hysteresis      escalation is immediate (once persistent); de-escalation from level L only
                    after *no* trigger of L or above has been true for L's persistence period
                    (the largest ``persistence_hours`` of L's triggers), then to the level that
                    then holds.
    data quality    a crossing during (or within its persistence window after) a fault period
                    found by ``faults.fault_periods`` carries ``data_quality_caveat=True``. A
                    crossing is never suppressed.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

TARP_VERSION = "0.6.0-t1"
DEFAULT_LEVELS = ("Green", "Amber", "Red", "Black")
NS_PER_DAY = 86_400e9
NS_PER_HOUR = 3_600e9
LOAD_ALIGN_TOLERANCE = pd.Timedelta(hours=3)
STEP_CAVEAT_DAYS = 2          # a data step is a fault at its instant, not for the rest of time
RATE_MIN_POINTS = 3
RATE_MIN_SPAN = 0.5           # fraction of the window the readings must span


# --------------------------------------------------------------------------- helpers
def _ts(x) -> pd.Timestamp:
    """Naive-UTC timestamp (the analytics time base)."""
    t = pd.Timestamp(x)
    if t.tzinfo is not None:
        t = t.tz_convert("UTC").tz_localize(None)
    return t


def _ns(index) -> np.ndarray:
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_convert("UTC").tz_localize(None)
    return idx.as_unit("ns").asi8.astype(np.float64)    # pandas 3 defaults to microseconds


def _dump(model) -> dict:
    return model.model_dump() if hasattr(model, "model_dump") else dict(model)


def _iso(t) -> str:
    return _ts(t).isoformat()


def _fmt(v: float) -> str:
    return f"{v:.4g}"


# --------------------------------------------------------------------------- envelope
@dataclass(frozen=True)
class Envelope:
    basis: str                       # "time" | "load"
    x: np.ndarray                    # ns since epoch (time) or driver value (load), ascending
    expected: np.ndarray
    lower: np.ndarray
    upper: np.ndarray
    load_driver: str | None = None
    source: str = ""

    @classmethod
    def from_dict(cls, envelope) -> Envelope:
        """From a dict / model shaped like ``schemas.DesignEnvelopeCreate``."""
        d = _dump(envelope)
        basis = d.get("basis", "time")
        pts = [_dump(p) for p in d["points"]]
        if len(pts) < 2:
            raise ValueError("an envelope needs at least two points")
        if basis == "time":
            xs = np.array([_ts(p["x"]).as_unit("ns").value for p in pts], dtype=np.float64)
        elif basis == "load":
            xs = np.array([float(p["x"]) for p in pts], dtype=np.float64)
            if not d.get("load_driver"):
                raise ValueError("a load-basis envelope needs load_driver")
        else:
            raise ValueError(f"unknown envelope basis {basis!r}")
        order = np.argsort(xs, kind="stable")
        col = {k: np.array([float(p[k]) for p in pts])[order]
               for k in ("expected", "lower", "upper")}
        if np.any(col["lower"] > col["upper"]):
            raise ValueError("envelope lower bound above upper bound")
        return cls(basis, xs[order], col["expected"], col["lower"], col["upper"],
                   d.get("load_driver"), d.get("source", ""))


def evaluate_envelope(envelope, x, value: float | None = None) -> dict:
    """Envelope at one abscissa (a date for basis ``time``, a driver value for ``load``), and
    the reading's position in it when ``value`` is given.

    Returns ``covered``, ``expected``, ``lower``, ``upper`` (None when not covered), and with a
    value ``position`` (inside / above / below / not_covered), ``margin`` (units, negative =
    outside), ``margin_upper`` (upper - value), ``margin_lower`` (value - lower), ``margin_frac``
    (margin / band half-width) and ``deviation`` (value - expected)."""
    env = envelope if isinstance(envelope, Envelope) else Envelope.from_dict(envelope)
    xv = float(_ts(x).as_unit("ns").value) if env.basis == "time" else float(x)
    out = _envelope_arrays(env, np.array([xv]),
                           None if value is None else np.array([float(value)]))
    row = {k: (None if not np.isfinite(v[0]) else float(v[0]))
           for k, v in out.items() if k not in ("covered", "position")}
    row["covered"] = bool(out["covered"][0])
    if value is not None:
        row["position"] = str(out["position"][0])
    else:
        for k in ("margin", "margin_upper", "margin_lower", "margin_frac", "deviation"):
            row.pop(k, None)
    return row


def _envelope_arrays(env: Envelope, xv: np.ndarray, values: np.ndarray | None) -> dict:
    covered = np.isfinite(xv) & (xv >= env.x[0]) & (xv <= env.x[-1])
    nan = np.full(len(xv), np.nan)

    def interp(col: np.ndarray) -> np.ndarray:
        out = nan.copy()
        out[covered] = np.interp(xv[covered], env.x, col)
        return out

    exp, lo, up = interp(env.expected), interp(env.lower), interp(env.upper)
    out = {"covered": covered, "expected": exp, "lower": lo, "upper": up}
    if values is None:
        return out
    v = np.asarray(values, dtype=float)
    m_up, m_lo = up - v, v - lo
    margin = np.fmin(m_up, m_lo)
    margin[~covered] = np.nan
    half = (up - lo) / 2.0
    with np.errstate(divide="ignore", invalid="ignore"):
        frac = np.where(half > 0, margin / half, np.nan)
    pos = np.where(~covered, "not_covered",
                   np.where(v > up, "above", np.where(v < lo, "below", "inside")))
    out.update(margin=margin, margin_upper=m_up, margin_lower=m_lo, margin_frac=frac,
               deviation=v - exp, position=pos)
    return out


def envelope_series(envelope, values: pd.Series, load: pd.Series | None = None
                    ) -> pd.DataFrame:
    """Envelope evaluated at every reading of ``values`` (a timestamp-indexed series).

    Basis ``load`` needs ``load`` (the driver series, timestamp-indexed); it is aligned to each
    reading by the nearest driver value within 3 hours (otherwise "not covered")."""
    env = envelope if isinstance(envelope, Envelope) else Envelope.from_dict(envelope)
    values = values.dropna()
    if env.basis == "time":
        xv = _ns(values.index)
    else:
        if load is None:
            xv = np.full(len(values), np.nan)
        else:
            ld = load.dropna()
            ld = ld[~ld.index.duplicated()].sort_index()
            xv = ld.reindex(values.index, method="nearest",
                            tolerance=LOAD_ALIGN_TOLERANCE).to_numpy(dtype=float) \
                if len(ld) else np.full(len(values), np.nan)
    out = _envelope_arrays(env, xv, values.to_numpy(dtype=float))
    frame = pd.DataFrame(out, index=values.index)
    frame.insert(0, "value", values.to_numpy(dtype=float))
    frame.insert(1, "x", xv)
    return frame


# --------------------------------------------------------------------------- plan
def _levels(plan) -> list[dict]:
    d = _dump(plan)
    levels = [_dump(lv) for lv in d["levels"]]
    for lv in levels:
        lv["triggers"] = [_dump(t) for t in lv.get("triggers", [])]
    levels.sort(key=lambda lv: lv["rank"])
    if len({lv["rank"] for lv in levels}) != len(levels):
        raise ValueError("TARP level ranks must be unique")
    return levels


def default_plan(amber: float, red: float, operator: str = ">=",
                 persistence_hours: float = 0.0) -> dict:
    """A simple Green / Amber / Red value plan (tests and examples)."""
    def lv(name, rank, thr):
        trig = [] if thr is None else [{"kind": "value", "basis": "reading", "operator": operator,
                                        "threshold": thr,
                                        "persistence_hours": persistence_hours}]
        return {"name": name, "rank": rank, "triggers": trig}
    return {"levels": [lv("Green", 0, None), lv("Amber", 1, amber), lv("Red", 2, red)],
            "source": "default_plan"}


def with_persistence(plan, hours: float) -> dict:
    """Copy of ``plan`` with every trigger's persistence set to ``hours`` (validation)."""
    d = _dump(plan)
    d = {**d, "levels": [{**_dump(lv), "triggers": [{**_dump(t), "persistence_hours": hours}
                                                     for t in _dump(lv).get("triggers", [])]}
                         for lv in d["levels"]]}
    return d


# --------------------------------------------------------------------------- triggers
def rolling_slope(t_ns: np.ndarray, v: np.ndarray, window_days: float) -> np.ndarray:
    """Least-squares slope (units/day) of the readings in ``[t - window, t]`` (both ends
    inclusive) at each reading. NaN until the window is fully covered (``t - window >= t0``),
    with fewer than 3 readings in it, or when they span less than half the window (a gap)."""
    n = len(v)
    out = np.full(n, np.nan)
    if n < RATE_MIN_POINTS:
        return out
    x = (t_ns - t_ns[0]) / NS_PER_DAY
    w = float(window_days)
    eps = 1e-9
    start = np.searchsorted(x, x - w - eps, side="left")     # first index inside the window
    xc = x - x.mean()                                         # centred: well conditioned sums
    vc = v - v.mean()

    def cum(a: np.ndarray) -> np.ndarray:
        return np.concatenate([[0.0], np.cumsum(a)])

    c1, cv, cxx, cxv = cum(xc), cum(vc), cum(xc * xc), cum(xc * vc)
    idx = np.arange(n)
    cnt = (idx + 1 - start).astype(float)
    sx = c1[idx + 1] - c1[start]
    sv = cv[idx + 1] - cv[start]
    sxx = cxx[idx + 1] - cxx[start]
    sxv = cxv[idx + 1] - cxv[start]
    with np.errstate(divide="ignore", invalid="ignore"):
        den = sxx - sx * sx / cnt
        slope = (sxv - sx * sv / cnt) / den
    span = x - x[start]
    ok = ((x - w >= -eps) & (cnt >= RATE_MIN_POINTS) & (span >= RATE_MIN_SPAN * w)
          & (den > 1e-12))
    out[ok] = slope[ok]
    return out


def _persistent(cond: np.ndarray, t_ns: np.ndarray, hours: float,
                fraction: float = 1.0) -> np.ndarray:
    """True where ``cond`` holds with persistence ``hours``.

    ``fraction`` = 1 (default, strict): the condition has been True at every reading since the
    start of the current True run, and that run is at least ``hours`` long. ``fraction`` < 1
    ("N of M" alarm delay): True now, the record covers ``[t - hours, t]`` and at least that
    fraction of the readings in it are True."""
    if hours <= 0:
        return cond.copy()
    if fraction < 1.0:
        start = np.searchsorted(t_ns, t_ns - hours * NS_PER_HOUR - 1.0, side="left")
        c = np.concatenate([[0], np.cumsum(cond.astype(int))])
        idx = np.arange(len(cond))
        share = (c[idx + 1] - c[start]) / (idx + 1 - start)
        covered = t_ns - hours * NS_PER_HOUR >= t_ns[0] - 1.0
        return cond & covered & (share >= fraction)
    run_start = np.full(len(cond), np.nan)
    start = np.nan
    for i, c in enumerate(cond):
        if c:
            if np.isnan(start):
                start = t_ns[i]
            run_start[i] = start
        else:
            start = np.nan
    with np.errstate(invalid="ignore"):
        return cond & ((t_ns - run_start) >= hours * NS_PER_HOUR - 1.0)


def _trigger_input(trig: dict, t_ns: np.ndarray, v: np.ndarray, margin: np.ndarray | None
                   ) -> np.ndarray:
    if trig["kind"] in ("rate", "tof"):
        if not trig.get("window_days"):
            raise ValueError(f"a {trig['kind']} trigger needs window_days")
        if trig["kind"] == "tof":
            from .tof import rolling_tof  # tof imports this module
            return rolling_tof(t_ns, v, float(trig["window_days"]))
        return rolling_slope(t_ns, v, float(trig["window_days"]))
    if trig.get("basis", "reading") == "envelope_margin":
        return margin if margin is not None else np.full(len(v), np.nan)
    return v


def _condition(trig: dict, x: np.ndarray) -> np.ndarray:
    thr = float(trig["threshold"])
    with np.errstate(invalid="ignore"):
        c = x >= thr if trig["operator"] == ">=" else x <= thr
    return c & np.isfinite(x)


def trigger_text(trig: dict, unit: str = "") -> str:
    u = f" {unit}" if unit else ""
    thr = _fmt(float(trig["threshold"]))
    p = float(trig.get("persistence_hours") or 0)
    held = f" for {_fmt(p)} h" if p > 0 else ""
    if trig["kind"] == "tof":
        return (f"time to failure {trig['operator']} {thr} d (inverse velocity over "
                f"{_fmt(float(trig['window_days']))} d){held}")
    if trig["kind"] == "rate":
        return (f"rate {trig['operator']} {thr}{u}/day over {_fmt(float(trig['window_days']))} d"
                f"{held}")
    if trig.get("basis", "reading") == "envelope_margin":
        return f"envelope margin {trig['operator']} {thr}{u}{held}"
    return f"reading {trig['operator']} {thr}{u}{held}"


# --------------------------------------------------------------------------- evaluation
def _caveat_intervals(faults) -> list[tuple[float, float]]:
    """Fault periods -> ``(start_ns, end_ns)``; a step fault counts for 2 days after it."""
    out = []
    for f in faults or ():
        if isinstance(f, dict):
            kind, start, end = f.get("kind"), f.get("start"), f.get("end")
        elif isinstance(f, tuple):
            start, end = f[0], f[1]
            kind = f[2] if len(f) > 2 else None
        else:
            kind, start, end = getattr(f, "kind", None), f.start, f.end
        s = _ts(start)
        if kind == "step":
            e = s + pd.Timedelta(days=STEP_CAVEAT_DAYS)
        elif end is None:
            e = pd.Timestamp.max
        else:
            e = _ts(end)
        out.append((float(s.as_unit("ns").value), float(e.as_unit("ns").value)))
    return out


def evaluate_tarp(plan, values: pd.Series, *, envelope=None, load: pd.Series | None = None,
                  faults=None, unit: str = "", sensor_code: str = "",
                  persistence_fraction: float = 1.0) -> dict:
    """Evaluate a TARP plan over a reading series.

    ``values``: timestamp-indexed readings (NaN dropped). ``envelope``: optional design
    envelope (needed by ``envelope_margin`` triggers). ``load``: driver series for a load-basis
    envelope. ``faults``: fault periods (``faults.FaultPeriod``, dicts or ``(start, end[,
    kind])`` tuples) that set ``data_quality_caveat`` on crossings inside them.
    ``persistence_fraction``: 1 = strict persistence (default, the plan semantics); < 1 = "N of
    M" (see ``_persistent``; an evaluated option, not the default).

    Returns ``{"status": <schemas.TarpStatus dict>, "timeline": DataFrame[value, rank, level,
    raw_rank], "segments": [{start, end, level, rank}], "envelope": DataFrame | None}``."""
    levels = _levels(plan)
    names = [lv["name"] for lv in levels]
    ranks = np.array([lv["rank"] for lv in levels])
    values = values.dropna().sort_index()
    values = values[~values.index.duplicated(keep="last")]
    t_ns = _ns(values.index)
    v = values.to_numpy(dtype=float)
    n = len(v)
    env = None if envelope is None else (
        envelope if isinstance(envelope, Envelope) else Envelope.from_dict(envelope))
    env_frame = envelope_series(env, values, load) if env is not None and n else None
    margin = None if env_frame is None else env_frame["margin"].to_numpy()

    # per level: instantaneous condition, persistent condition, and per-trigger detail
    inst = np.zeros((len(levels), n), dtype=bool)
    held = np.zeros((len(levels), n), dtype=bool)
    detail: list[list[tuple[dict, np.ndarray, np.ndarray]]] = []
    for k, lv in enumerate(levels):
        rows = []
        for trig in lv["triggers"]:
            x = _trigger_input(trig, t_ns, v, margin)
            c = _condition(trig, x)
            h = _persistent(c, t_ns, float(trig.get("persistence_hours") or 0),
                            persistence_fraction)
            inst[k] |= c
            held[k] |= h
            rows.append((trig, x, h))
        detail.append(rows)
    clear_hours = [max([float(t.get("persistence_hours") or 0) for t in lv["triggers"]] or [0])
                   for lv in levels]

    def top(mask_col: np.ndarray) -> int:
        hits = np.flatnonzero(mask_col)
        return int(hits[-1]) if len(hits) else 0

    level_idx = np.zeros(n, dtype=int)
    raw_idx = np.zeros(n, dtype=int)
    crossings: list[dict] = []
    caveats = _caveat_intervals(faults)
    cur, clear_since = 0, np.nan
    for i in range(n):
        r = top(held[:, i])
        raw_idx[i] = r
        if r > cur:
            crossings.append(_crossing(i, cur, r, levels, detail, values.index, t_ns, v, unit,
                                       caveats))
            cur, clear_since = r, np.nan
        elif r < cur:
            if inst[cur:, i].any():                 # something at/above cur still true
                clear_since = np.nan
            else:
                if np.isnan(clear_since):
                    clear_since = t_ns[i]
                if t_ns[i] - clear_since >= clear_hours[cur] * NS_PER_HOUR - 1.0:
                    crossings.append(_crossing(i, cur, r, levels, detail, values.index, t_ns, v,
                                               unit, caveats, clear_hours[cur]))
                    cur, clear_since = r, np.nan
        else:
            clear_since = np.nan
        level_idx[i] = cur

    timeline = pd.DataFrame({"value": v, "rank": ranks[level_idx] if n else [],
                             "level": [names[j] for j in level_idx],
                             "raw_rank": ranks[raw_idx] if n else []}, index=values.index)
    segments = []
    for c_start, c_end, j in _runs(level_idx):
        segments.append({"start": _iso(values.index[c_start]), "end": _iso(values.index[c_end]),
                         "level": names[j], "rank": int(ranks[j])})

    status = {"sensor_code": sensor_code, "level": names[level_idx[-1]] if n else names[0],
              "rank": int(ranks[level_idx[-1]] if n else ranks[0]),
              "since": (crossings[-1]["at"] if crossings
                        else (_iso(values.index[0]) if n else None)),
              "envelope": "none", "envelope_margin": None,
              "crossings": crossings, "levels": names}
    if env is not None:
        status.update(_latest_envelope(env_frame))
    return {"status": status, "timeline": timeline, "segments": segments,
            "envelope": env_frame}


def _runs(idx: np.ndarray):
    if not len(idx):
        return
    start = 0
    for i in range(1, len(idx) + 1):
        if i == len(idx) or idx[i] != idx[start]:
            yield start, i - 1, int(idx[start])
            start = i


def _latest_envelope(env_frame: pd.DataFrame | None) -> dict:
    if env_frame is None or env_frame.empty:
        return {"envelope": "not_covered", "envelope_margin": None}
    last = env_frame.iloc[-1]
    m = float(last["margin"])
    return {"envelope": str(last["position"]),
            "envelope_margin": round(m, 6) if np.isfinite(m) else None}


def _crossing(i: int, frm: int, to: int, levels: list[dict], detail, index, t_ns, v, unit,
              caveats, cleared_hours: float | None = None) -> dict:
    at = _ts(index[i])
    value = float(v[i])
    if to > frm:
        fired = [(trig, x) for trig, x, h in detail[to] if h[i]]
        trig, x = fired[0]
        text = trigger_text(trig, unit)
        obs = float(x[i])
        if trig["kind"] == "tof":
            text += f" (predicted {_fmt(obs)} d)"
            value = obs
        elif trig["kind"] == "rate":
            text += f" (observed {_fmt(obs)} {unit}/day)".replace("  ", " ")
            value = obs
        elif trig.get("basis") == "envelope_margin":
            text += f" (margin {_fmt(obs)} {unit})".replace("  ", " ")
            value = obs
        else:
            text += f" (reading {_fmt(obs)} {unit})".replace("  ", " ")
        if len(fired) > 1:
            text += f"; +{len(fired) - 1} more trigger(s)"
    else:
        h = cleared_hours or 0
        text = (f"{levels[frm]['name']} conditions clear"
                + (f" for {_fmt(h)} h" if h > 0 else ""))
    lookback = max([float(t.get("persistence_hours") or 0) for t, _x, _h in detail[max(to, frm)]]
                   or [0]) * NS_PER_HOUR + NS_PER_HOUR
    lo, hi = t_ns[i] - lookback, t_ns[i]
    caveat = any(s <= hi and e >= lo for s, e in caveats)
    return {"at": at.isoformat(), "from_level": levels[frm]["name"],
            "to_level": levels[to]["name"], "trigger": text,
            "value": round(value, 6) if np.isfinite(value) else None,
            "data_quality_caveat": bool(caveat)}


# --------------------------------------------------------------------------- asset level
def plan_of(ad, code: str):
    return (getattr(ad, "tarp_plans", None) or {}).get(code)


def envelope_of(ad, code: str):
    return (getattr(ad, "design_envelopes", None) or {}).get(code)


def evaluate_sensor(ad, code: str, plan=None, envelope=None, *,
                    persistence_hours: float | None = None,
                    persistence_fraction: float = 1.0) -> dict | None:
    """``evaluate_tarp`` for one instrument of an ``AssetData``: readings from
    ``ad.get_series``, load from the envelope's driver, caveats from ``faults.fault_periods``.

    ``plan`` / ``envelope`` default to ``ad.tarp_plans[code]`` / ``ad.design_envelopes[code]``.
    ``persistence_hours`` overrides every trigger's persistence (validation only). Returns None
    when the instrument has neither a plan nor an envelope."""
    from .faults import fault_periods

    plan = plan if plan is not None else plan_of(ad, code)
    envelope = envelope if envelope is not None else envelope_of(ad, code)
    if plan is None and envelope is None:
        return None
    df = ad.get_series(code)
    values = pd.Series(df["value"].to_numpy(dtype=float),
                       index=pd.DatetimeIndex(df["timestamp"]))
    load = None
    if envelope is not None and _dump(envelope).get("basis") == "load":
        drv = _dump(envelope).get("load_driver")
        if drv in getattr(ad, "driver_sensors", {}):
            load = ad.driver_series(drv, "h")
    unit = ad.spec(code).unit
    if plan is None:
        status = {"sensor_code": code, "level": None, "rank": None, "since": None,
                  "envelope": "none", "envelope_margin": None, "crossings": [], "levels": []}
        env_frame = envelope_series(envelope, values, load) if len(values) else None
        status.update(_latest_envelope(env_frame))
        return {"status": status, "timeline": None, "segments": [], "envelope": env_frame}
    if persistence_hours is not None:
        plan = with_persistence(plan, persistence_hours)
    faults = fault_periods(ad, code) if len(values) else []
    return evaluate_tarp(plan, values, envelope=envelope, load=load, faults=faults, unit=unit,
                         sensor_code=code, persistence_fraction=persistence_fraction)


def tarp_status(ad, code: str, plan=None, envelope=None) -> dict | None:
    """``schemas.TarpStatus`` dict for one instrument (None without plan and envelope).
    Memoised on the accessor when plan and envelope come from it."""
    if plan is None and envelope is None:
        out = ad.memo(("tarp", code), lambda: evaluate_sensor(ad, code))
    else:
        out = evaluate_sensor(ad, code, plan, envelope)
    return None if out is None else out["status"]


def design_signal(ad, code: str, plan=None, envelope=None) -> dict | None:
    """Value for ``Health.design_signal``: the TARP / envelope status, computed independently
    of the statistical health (None when the instrument has no plan and no envelope)."""
    return tarp_status(ad, code, plan, envelope)


def with_signals(health: dict, design: dict | None) -> dict:
    """``health`` (from ``health.assess``) plus ``statistical_signal`` (= its ``status``,
    untouched) and ``design_signal``. Returns a new dict; the two signals are never merged."""
    return {**health, "statistical_signal": health["status"], "design_signal": design}


def evidence_line(status: dict | None, unit: str = "") -> str | None:
    """Plain-language RCA evidence line for a TARP status, e.g. "Design TARP Amber since
    2026-05-03 (reading >= 12 mm). ..." (None without a plan)."""
    if not status or status.get("level") is None:
        return None
    levels = status.get("levels") or []
    base = levels[0] if levels else None
    xs = status.get("crossings") or []
    env = status.get("envelope")
    env_txt = ""
    if env in ("above", "below"):
        env_txt = (f" The latest reading is {env} the design envelope (margin "
                   f"{_fmt(status['envelope_margin'])} {unit}).").replace("  ", " ")
    elif env == "inside":
        env_txt = " The latest reading is inside the design envelope."
    if status["level"] == base:
        ups = [c for c in xs if levels.index(c["to_level"]) > levels.index(c["from_level"])]
        hist = (f" {len(ups)} escalation(s) in the record, the last to {ups[-1]['to_level']} at "
                f"{ups[-1]['at'][:10]}." if ups else " No crossing in the record.")
        return f"Design TARP {base} (base level).{hist}{env_txt}"
    last = xs[-1] if xs else None
    since = (status.get("since") or "")[:10]
    why = f" ({last['trigger']})" if last else ""
    caveat = " Data-quality caveat: a fault was flagged at the crossing." \
        if last and last.get("data_quality_caveat") else ""
    return f"Design TARP {status['level']} since {since}{why}.{caveat}{env_txt}"


__all__ = ["DEFAULT_LEVELS", "Envelope", "TARP_VERSION", "default_plan", "design_signal",
           "envelope_series", "evaluate_envelope", "evaluate_sensor", "evaluate_tarp",
           "evidence_line", "rolling_slope", "tarp_status", "trigger_text", "with_persistence",
           "with_signals"]
