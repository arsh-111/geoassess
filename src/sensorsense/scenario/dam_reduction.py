"""Dam instruments for the v0.6 reduction layer (raw units, profiles, calibrations, manual).

Added on top of the reference dam without touching it: everything here draws from its own
random stream (``[seed, SALT]``), so the readings of the existing instruments stay
byte-identical.

BP-01  barometer (driver ``barometric_pressure``), kPa, at the crest weather station.
IP-01  traversing inclinometer in the downstream shell: 30 m casing, 0.5 m interval (60 depths),
       about monthly surveys. A slip surface at 12.25 m (interval 12.0-12.5 m, reading depth
       ``SHEAR_ZONE_DEPTH_M`` = 12.5 m) takes the movement, which starts with the toe-drain
       clogging (EV-DRAIN) and accelerates with it; the casing below 20 m does not move.
       Faults: two bias-shift surveys and a probe change that rotates the probe axes by 2 deg.
       Scalar ``readings``: the true top-of-casing resultant (mm, vs the baseline survey) on the
       survey dates.
VW-01  unvented vibrating-wire piezometer in the clay core: raw digits and thermistor
       temperature (``raw_units``); two certificates (linear, then polynomial after the logger
       / readout swap EV-SWAP); the true pore pressure is in ``reduction_truth``. Scalar
       ``readings``: what the logger stored, i.e. kPa converted with the installation
       certificate only, without thermal or barometric correction. It therefore carries the
       barometric swings and a step at the swap, which the reduction layer removes.
PZ-05  manual dip readings (irregular, weekly to monthly, gaps over 30 days, dip-meter change)
       next to its logger; they read the true pressure, so they disagree with the logger after
       its wrong zero (EV-OFFSET).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.signal import lfilter

from ..contracts.domain import GroundTruthEvent, SensorDefinition
from . import layout, loads, profiles, raw_units
from .events import DRAIN_RAMP_DAYS
from .physics import Response, driven, s_ramp
from .sensors import RESERVOIR_REFERENCE, WATER_UNIT_WEIGHT

SALT = 606
D = pd.Timedelta(days=1)
BP, IP, VW, MANUAL = "BP-01", "IP-01", "VW-01", "PZ-05"
CODES = (BP, IP, VW)

# ------------------------------------------------------------------ IP-01 (profile)
IP_STATION, IP_OFFSET = 225.0, 62.0
IP_TOP_LEVEL = round(layout.CREST_LEVEL - (IP_OFFSET - layout.CREST_WIDTH / 2)
                     / layout.DOWNSTREAM_SLOPE, 2)          # casing top on the slope surface
IP_DEPTH_M = 30.0
IP_INTERVAL_M = profiles.DEFAULT_INTERVAL_M
IP_K = profiles.DEFAULT_K
SLIP_SURFACE_DEPTH_M = 12.25
SHEAR_ZONE_DEPTH_M = 12.5            # reading depth of the interval [12.0, 12.5] m
SHEAR_WEIGHTS = {12.0: 0.2, 12.5: 0.6, 13.0: 0.2}
ELASTIC_DEPTH_M = 20.0               # elastic (reservoir / rain) bending above this depth
STABLE_SECTION_M = (20.0, 30.0)      # true movement exactly zero here (fixed bottom in rock)
B_RATIO = 0.27                       # shear direction 15 deg from A+ towards B+
CREEP_MM_PER_DAY = 0.004
DRAIN_SHEAR_MM_PER_DAY_PER_KPA = 0.008
IP_ONSET_DAYS = 14                   # after the start of EV-DRAIN (between PZ-03 and PZ-04)
IP_RESPONSES = {"rainfall": Response(0.03, delay_h=30, tau_h=72),
                "water_level": Response(0.05, delay_h=48, tau_h=96)}
PROBE_1 = profiles.Probe("PRB-0417", zero_a=11.0, zero_b=-7.0)
ROTATION_DEG = 2.0
PROBE_2 = profiles.Probe("PRB-0582", zero_a=4.0, zero_b=9.0, rotation_deg=ROTATION_DEG)
BIAS_FAULTS = ((0.30, profiles.SurveyFault("a", "0", 9.0)),
               (0.62, profiles.SurveyFault("b", "0", -7.0)))
ROTATION_AT = 0.80                   # fraction of the survey list where the probe changes
READERS = ("JS", "MK", "TO")

# ------------------------------------------------------------------ VW-01 (raw units)
VW_LOCATION = (180.0, 0.0, 508.0)    # station, offset, elevation (clay core)
VW_BASE = 175.0
VW_RESPONSES = {"rainfall": Response(0.08, delay_h=12, tau_h=24),
                "water_level": Response(0.62 * WATER_UNIT_WEIGHT, delay_h=84, tau_h=48)}
VW_DIGIT_NOISE = 0.2
SWAP_BEFORE_END = 120 * D - pd.Timedelta(hours=14)
CERT_1 = {"serial": "4500S-21-4417", "method": "linear", "coefficients": [-0.14215],
          "zero_reading": 8752.4, "thermal_factor": 0.048, "zero_temperature_c": 21.3,
          "zero_barometric_kpa": 100.62,
          "source": "Factory certificate 4500S-21-4417 (synthetic), linear gauge factor"}
CERT_2_POLY = (1.05e-6, -0.1601)     # A, B; C re-zeroes the new readout at R0
CERT_2_ZERO = 8789.8                 # the swap shifts the zero reading by +37.4 digits
CERT_2 = {"serial": "4500S-25-0932", "method": "polynomial", "thermal_factor": 0.051,
          "source": "Certificate 4500S-25-0932 (synthetic): new readout after the logger "
                    "swap, polynomial, re-zeroed in place"}

# ------------------------------------------------------------------ BP-01, PZ-05 manual
BP_LOCATION = (380.0, 3.5, 546.0)
BP_NOISE = 0.01
MANUAL_NOISE = 0.3
DIP_METERS = ("DIP-112", "DIP-207")


def definitions() -> list[SensorDefinition]:
    from ..bim.dam import to_enu  # bim.dam imports scenario.layout; avoid a cycle at import

    return [
        SensorDefinition(BP, "barometer", "kPa", "driver",
                         "Barometer (station pressure) at the crest weather station",
                         to_enu(*BP_LOCATION), "site", "weather_station", (),
                         limits=(90.0, 110.0)),
        SensorDefinition(IP, "inclinometer_profile", "mm", "response",
                         "Traversing inclinometer, downstream shell: 30 m casing, 0.5 m "
                         "interval, monthly surveys (top-of-casing resultant)",
                         to_enu(IP_STATION, IP_OFFSET, IP_TOP_LEVEL), "downstream_shell",
                         "ip01_casing", ("rainfall", "water_level"), alert_level=25.0),
        SensorDefinition(VW, "vw_piezometer", "kPa", "response",
                         "Vibrating-wire piezometer (unvented) in the clay core",
                         to_enu(*VW_LOCATION), "core", "core", ("rainfall", "water_level"),
                         alert_level=250.0),
    ]


def true_lags() -> dict[tuple[str, str], float]:
    out = {(IP, d): float(r.delay_h) for d, r in IP_RESPONSES.items()}
    out.update({(VW, d): float(r.delay_h) for d, r in VW_RESPONSES.items()})
    return out


@dataclass
class DamReduction:
    series: dict[str, np.ndarray]                 # hourly: BP-01, IP-01 (top resultant), VW-01
    readings: dict[str, pd.DataFrame]
    profile_surveys: dict[str, list[dict]] = field(default_factory=dict)
    raw_units: dict[str, pd.DataFrame] = field(default_factory=dict)
    calibrations: dict[str, list[dict]] = field(default_factory=dict)
    manual_readings: dict[str, pd.DataFrame] = field(default_factory=dict)
    reduction_truth: dict[str, dict] = field(default_factory=dict)
    swap_event: GroundTruthEvent | None = None
    ip_onset: pd.Timestamp | None = None


def build(sc, seed: int, with_incidents: bool = True) -> DamReduction:
    """``sc`` is the reference ``simulate.Scenario`` (run with the same ``with_incidents``)."""
    index: pd.DatetimeIndex = sc.index
    drv = sc.drivers
    n = len(index)
    rng = np.random.default_rng([abs(int(seed)), SALT])
    events = {e.event_id: e for e in sc.events}
    inside = lambda ts: index[0] <= ts <= index[-1]  # noqa: E731

    # ---- BP-01
    baro = loads.barometric_pressure(index, rng, drv.rainfall)
    bp = baro + rng.normal(0, BP_NOISE, n)

    # ---- VW-01: true pore pressure, gauge temperature, certificates, digits
    p_true = (VW_BASE
              + driven(VW_RESPONSES["water_level"], drv.reservoir - RESERVOIR_REFERENCE)
              + driven(VW_RESPONSES["rainfall"], drv.rainfall))
    gauge_t = 19.5 + 0.12 * _damped(drv.air_temp - 24.0, 720.0) + rng.normal(0, 0.02, n)
    temp_rec = np.round(gauge_t, 1)
    swap = index[-1] - SWAP_BEFORE_END
    cert1 = dict(CERT_1, valid_from=(index[0] - 400 * D).normalize(), valid_to=None)
    certs = [cert1]
    if inside(swap):
        i = index.get_loc(swap)
        a, b = CERT_2_POLY
        c = round(-(a * CERT_2_ZERO ** 2 + b * CERT_2_ZERO), 4)
        cert1["valid_to"] = swap
        certs.append(dict(CERT_2, coefficients=[a, b, c], zero_reading=CERT_2_ZERO,
                          zero_temperature_c=float(temp_rec[i]),
                          zero_barometric_kpa=round(float(baro[i]), 2),
                          valid_from=swap, valid_to=None))
    physical = certs if with_incidents else [dict(cert1, valid_to=None)]
    digits_true = raw_units.raw_digits(index, p_true, gauge_t, baro, physical)
    digits = np.round(digits_true + rng.normal(0, VW_DIGIT_NOISE, n), 1)
    logger = raw_units.certificate_pressure(cert1, digits)   # installation cert, uncorrected

    # ---- IP-01: true displacement, surveys
    dep = profiles.depths(IP_DEPTH_M, IP_INTERVAL_M)
    w_shear = np.array([SHEAR_WEIGHTS.get(float(z), 0.0) for z in dep])
    w_el = np.clip(ELASTIC_DEPTH_M + IP_INTERVAL_M - dep, 0.0, None) * (dep <= ELASTIC_DEPTH_M)
    w_el = w_el / w_el.sum()
    shear, elastic, ip_onset = ip_motion(index, drv, events, with_incidents)
    top_a = shear + elastic
    top_b = B_RATIO * shear + 0.1 * elastic

    schedule = profiles.monthly_schedule(index, rng)
    sin0_a, sin0_b = profiles.initial_casing(len(dep), rng)
    readers = [str(rng.choice(READERS)) for _ in schedule]
    ns = len(schedule)
    pos = index.get_indexer(schedule)
    base_j = int(pos[0]) if ns else 0
    top_res = np.hypot(top_a - top_a[base_j], top_b - top_b[base_j])

    bias_at = {int(round(f * (ns - 1))): fault for f, fault in BIAS_FAULTS} if ns >= 6 else {}
    rot_at = int(round(ROTATION_AT * (ns - 1))) if ns >= 6 else None
    surveys, true_profiles = [], []
    base_inc = None
    for s, (ts, j) in enumerate(zip(schedule, pos, strict=True)):
        inc_a = shear[j] * w_shear + elastic[j] * w_el                    # mm since install
        inc_b = B_RATIO * shear[j] * w_shear + 0.1 * elastic[j] * w_el
        probe = PROBE_2 if (rot_at is not None and s >= rot_at and with_incidents) else PROBE_1
        faults = [bias_at[s]] if (s in bias_at and with_incidents) else []
        notes = (f"probe change: {PROBE_1.serial} -> {PROBE_2.serial}"
                 if probe is PROBE_2 and s == rot_at else None)
        sv = profiles.Survey(ts, probe, readers[s], faults, notes)
        reads = profiles.traverse(sv, sin0_a + inc_a / (1000 * IP_INTERVAL_M),
                                  sin0_b + inc_b / (1000 * IP_INTERVAL_M), rng, k=IP_K)
        surveys.append(profiles.survey_dict(sv, dep, reads))
        if base_inc is None:
            base_inc = (inc_a, inc_b)
        rel_a, rel_b = inc_a - base_inc[0], inc_b - base_inc[1]
        true_profiles.append({
            "timestamp": ts,
            "incremental_a_mm": np.round(rel_a, 4).tolist(),
            "incremental_b_mm": np.round(rel_b, 4).tolist(),
            "cumulative_a_mm": np.round(profiles.cumulative_from_bottom(rel_a), 4).tolist(),
            "cumulative_b_mm": np.round(profiles.cumulative_from_bottom(rel_b), 4).tolist()})

    # ---- PZ-05 manual dip readings (true pressure: no logger offset)
    pz5 = np.asarray(sc.series[MANUAL], dtype=float).copy()
    offset = events.get("EV-OFFSET")
    if offset is not None and with_incidents:
        pz5[index >= offset.start] -= 6.0
    times = raw_units.manual_schedule(index[0], index[-1], rng)
    hourly = np.clip(index.get_indexer(pd.DatetimeIndex(times).floor("h")), 0, n - 1)
    values = np.round(pz5[hourly] + rng.normal(0, MANUAL_NOISE, len(times)), 1)
    change_k = len(times) // 2
    notes_pool = [None, None, None, "dry weather", "after rain", "collar cap re-seated",
                  "water clear", "access via toe road"]
    note_draw = rng.integers(0, len(notes_pool), len(times))
    manual_rows, gaps = [], []
    for k, ts in enumerate(times):
        note = notes_pool[int(note_draw[k])]
        if k == change_k:
            note = f"new dip meter {DIP_METERS[1]} (replaces {DIP_METERS[0]})"
        manual_rows.append({"timestamp": ts, "value": float(values[k]),
                            "reader_id": readers[k % ns] if ns else READERS[k % 3],
                            "probe_serial": DIP_METERS[1] if k >= change_k else DIP_METERS[0],
                            "notes": note})
        if k and (ts - times[k - 1]) > 30 * D:
            gaps.append({"from": times[k - 1], "to": ts,
                         "days": round((ts - times[k - 1]) / D, 2)})
    manual = pd.DataFrame(manual_rows, columns=["timestamp", "value", "reader_id",
                                                "probe_serial", "notes"])

    # ---- assemble
    series = {BP: bp, IP: top_res, VW: logger}
    readings = {BP: _frame(index, bp), VW: _frame(index, logger),
                IP: pd.DataFrame({"timestamp": pd.DatetimeIndex(schedule),
                                  "value": np.round(top_res[pos], 3)})}
    swap_event = None
    truth_vw: dict = {
        "true_pressure": _frame(index, p_true, 4), "unit": "kPa", "unvented": True,
        "barometer": BP, "readings_layer": "logger kPa: installation certificate "
        f"{CERT_1['serial']} only, no thermal or barometric correction",
        "digit_noise": VW_DIGIT_NOISE, "thermistor_resolution_c": 0.1,
        "probe_serial_before": CERT_1["serial"]}
    if len(certs) == 2 and with_incidents:
        i = index.get_loc(swap)
        step_digits = float(raw_units.invert_certificate(certs[1], 0.0)
                            - raw_units.invert_certificate(certs[0], 0.0))
        p_cert1 = p_true[i] - raw_units._corrections(certs[0], gauge_t[i:i + 1], baro[i:i + 1])
        r2 = raw_units.raw_digits(index[i:i + 1], p_true[i:i + 1], gauge_t[i:i + 1],
                                  baro[i:i + 1], certs[1:])
        step_kpa = float(raw_units.certificate_pressure(certs[0], r2)[0] - p_cert1[0])
        step_raw = float(r2[0] - raw_units.invert_certificate(certs[0], p_cert1)[0])
        truth_vw.update({"swap_at": swap, "probe_serial_after": certs[1]["serial"],
                         "zero_shift_digits": round(step_digits, 2),
                         "raw_step_digits": round(step_raw, 2),
                         "logger_step_kpa": round(step_kpa, 3)})
        swap_event = GroundTruthEvent(
            "EV-SWAP", "instrument", swap,
            f"VW-01 readout / logger swapped; certificate {certs[1]['serial']} (polynomial, "
            f"re-zeroed) replaces {certs[0]['serial']} (linear). Raw digits step by "
            f"{step_raw:+.1f}; the stored kPa (still converted with the old certificate) steps "
            f"by {step_kpa:+.2f} kPa. A recorded instrument change, not a structural signal.",
            {VW: "known_instrument_change"})

    rot_ts = schedule[rot_at] if rot_at is not None and with_incidents else None
    truth_ip = {
        "unit": "mm", "k": IP_K, "interval_m": IP_INTERVAL_M, "depth_m": IP_DEPTH_M,
        "n_depths": len(dep), "shear_zone_depth_m": SHEAR_ZONE_DEPTH_M,
        "slip_surface_depth_m": SLIP_SURFACE_DEPTH_M,
        "shear_zone_interval_m": [SHEAR_ZONE_DEPTH_M - IP_INTERVAL_M, SHEAR_ZONE_DEPTH_M],
        "stable_section_m": list(STABLE_SECTION_M),
        "a_axis": "A+ downstream (local north), B+ local east; azimuth clockwise from A+",
        "movement_azimuth_deg": round(float(np.degrees(np.arctan(B_RATIO))), 2),
        "baseline_timestamp": schedule[0] if ns else None,
        "onset": ip_onset,
        "zero_offsets": {PROBE_1.serial: [PROBE_1.zero_a, PROBE_1.zero_b],
                         PROBE_2.serial: [PROBE_2.zero_a, PROBE_2.zero_b]},
        "bias_shift_surveys": [
            {"timestamp": schedule[s], "axis": f.axis.upper(), "face": f.face,
             "error_units": f.error_units,
             "error_mm_per_interval": round(profiles.bias_error_mm(
                 f.error_units if f.face == "0" else -f.error_units, k=IP_K,
                 interval_m=IP_INTERVAL_M), 4)}
            for s, f in sorted(bias_at.items()) if with_incidents],
        "rotation_deg": ROTATION_DEG if rot_ts is not None else 0.0,
        "rotation_from": rot_ts,
        "probe_serial_before": PROBE_1.serial,
        "probe_serial_after": PROBE_2.serial if rot_ts is not None else PROBE_1.serial,
        "true_profiles": true_profiles,
        "true_top_resultant": readings[IP].copy(),
        "readings_layer": "true top-of-casing resultant (mm) vs the baseline survey",
    }
    truth_manual = {"manual": True, "unit": "kPa", "noise_kpa": MANUAL_NOISE,
                    "probe_changes": [{"timestamp": times[change_k], "from": DIP_METERS[0],
                                       "to": DIP_METERS[1]}] if times else [],
                    "gaps_over_30_days": gaps,
                    "logger_offset_from": offset.start if offset is not None else None,
                    "logger_offset_kpa": 6.0,
                    "note": "manual dips read the true pressure; the logger has a +6 kPa "
                            "wrong zero from EV-OFFSET"}
    return DamReduction(
        series=series, readings=readings, profile_surveys={IP: surveys},
        raw_units={VW: pd.DataFrame({"timestamp": index, "digits": digits,
                                     "temperature_c": temp_rec})},
        calibrations={VW: certs}, manual_readings={MANUAL: manual},
        reduction_truth={IP: truth_ip, VW: truth_vw, MANUAL: truth_manual,
                         BP: {"unit": "kPa", "driver": "barometric_pressure",
                              "kind": "station pressure, mean 101 kPa"}},
        swap_event=swap_event, ip_onset=ip_onset)


def ip_motion(index: pd.DatetimeIndex, drv, events: dict, with_incidents: bool
              ) -> tuple[np.ndarray, np.ndarray, pd.Timestamp | None]:
    """IP-01 true motion (no randomness): shear at the slip surface (creep, plus the drain
    clogging's pore-pressure-driven shear), elastic bending, and the onset (if inside)."""
    elastic = (driven(IP_RESPONSES["water_level"], drv.reservoir - RESERVOIR_REFERENCE)
               + driven(IP_RESPONSES["rainfall"], drv.rainfall))
    days = np.asarray((index - index[0]) / D, dtype=float)
    shear = CREEP_MM_PER_DAY * days
    ip_onset = None
    drain = events.get("EV-DRAIN")
    if drain is not None:
        onset = drain.start + IP_ONSET_DAYS * D
        full = drain.start + DRAIN_RAMP_DAYS * D
        excess = (22.0 * s_ramp(index, onset, (full - onset) / D)
                  * (1.0 + 0.04 * (drv.reservoir - RESERVOIR_REFERENCE)))
        if with_incidents:
            shear = shear + np.cumsum(DRAIN_SHEAR_MM_PER_DAY_PER_KPA * excess / 24.0)
        if index[0] <= drain.start <= index[-1]:
            ip_onset = onset
    return shear, elastic, ip_onset


def ip_top_resultant(shear: np.ndarray, elastic: np.ndarray, base_j: int) -> np.ndarray:
    """Top-of-casing resultant (mm) relative to the baseline survey at hourly index base_j."""
    top_a = shear + elastic
    top_b = B_RATIO * shear + 0.1 * elastic
    return np.hypot(top_a - top_a[base_j], top_b - top_b[base_j])


def _damped(x: np.ndarray, tau_h: float) -> np.ndarray:
    """Heat diffusing to a buried gauge: two cascaded exponential filters (delay ~2 tau)."""
    a = float(np.exp(-1.0 / tau_h))
    y = lfilter([1 - a], [1.0, -a], x, zi=[a * x[0]])[0]
    return lfilter([1 - a], [1.0, -a], y, zi=[a * y[0]])[0]


def _frame(index: pd.DatetimeIndex, values: np.ndarray, decimals: int = 3) -> pd.DataFrame:
    return pd.DataFrame({"timestamp": index, "value": np.round(values, decimals)})
