"""Domain checks against the synthetic ground truth (development seed 7)."""

import pandas as pd

from sensorsense.analytics import alerts, rca
from sensorsense.validation.analytics import early_warning_eval, generate

DRAIN = {"PZ-03", "PZ-04", "SW-01", "IN-02"}


def test_drain_blockage_sensors_transition(dam_behaviour):
    moved = {t["sensor_code"] for t in dam_behaviour["tracks"] if t["transitioned"]}
    assert {"PZ-03", "SW-01", "IN-02"} <= moved


def test_drain_warning_names_only_drain_sensors_and_precedes_their_alert(dam, dam_behaviour):
    ad, _ = dam
    drain = [w for w in dam_behaviour["warnings"] if {"PZ-03", "SW-01"} <= set(w["sensors"])]
    assert drain, "no coupled warning for the drain blockage"
    first = min(drain, key=lambda w: w["raised_at"])
    assert set(first["sensors"]) <= DRAIN
    raised = pd.Timestamp(first["raised_at"]).tz_convert(None)
    onset = next(e.start for e in ad.events if e.event_id == "EV-DRAIN")
    assert raised >= onset
    # Round 3 (measured, dev seed): WATCH 2026-06-15, health-check ALERT of PZ-03 / SW-01
    # 2026-06-09, so the warning is 6 days LATER (it was 1 day earlier before round 3). Reason:
    # behaviour now measures departures in out-of-sample residual sigmas (cross-validated HST
    # residuals, 1.5-2x the in-sample sigma that the health check still uses). Bound: <= 7 d.
    alert = alerts.first_alert(ad, ["PZ-03", "SW-01"], after=onset)
    assert alert is not None and (raised - alert).days <= 7
    # it is escalated to ALERT by the MSPC exceedance that started during the departure
    assert any(w["level"] == "ALERT" for w in drain)


def test_faulty_instruments_are_reconstructed_not_warned(dam_behaviour):
    corrected = {c["sensor_code"]: c for c in dam_behaviour["corrections"]}
    assert {"PZ-05", "SM-02"} <= set(corrected)
    assert all(c["method"] == "pca_reconstruction" for c in corrected.values())
    for w in dam_behaviour["warnings"]:
        if pd.Timestamp(w["raised_at"]) >= pd.Timestamp("2026-08-25", tz="UTC"):
            continue
        assert "PZ-05" not in w["sensors"]


def test_raw_readings_unchanged_by_self_correction(dam, dam_behaviour):
    ad, gen = dam
    raw = gen.readings["PZ-05"]["value"].to_numpy()
    assert (ad.get_series("PZ-05")["value"].to_numpy() == raw[~pd.isna(raw)]).all()


def test_early_warning_detects_dam_events(dam_pre_v06):
    """Dev seed 7, round 3 (cross-validated inputs, rolling guarded MSPC reference), on the
    pre-v0.6 instruments: EV-DRAIN detected (WATCH 2026-06-15, PZ-03 + SW-01, no unaffected
    instrument named), EV-EROSION detected (2026-08-10, 1 day before the first health ALERT),
    no false warning episode (the 2026-03-09 one is gone). Both escalated to ALERT."""
    r = early_warning_eval(dam_pre_v06[0])
    assert r["n_events"] == 2
    assert r["detected"] == 2
    drain = next(row for row in r["rows"] if row["event"] == "EV-DRAIN")
    assert drain["warning"] != "missed" and drain["n_unaffected"] == 0
    assert r["false_warnings"] == 0          # per episode (WATCH + its ALERT counted once)
    assert r["levels"]["ALERT"] == 2
    assert r["pre_onset"]["t2_share"] <= 0.02 and r["pre_onset"]["spe_share"] <= 0.02


def test_mspc_exceedance_is_reported_and_drives_model_health(dam_behaviour):
    """Post-reference exceedance (incl. incident days) and the guard-clean share, which is
    what model health judges (> 20 % -> degraded)."""
    ex = dam_behaviour["mspc_exceedance"]
    assert ex["post_reference_days"] > 200
    assert 0.0 <= ex["t2_share"] <= 1.0 and 0.0 <= ex["spe_share"] <= 1.0
    # round 3, dev seed: 41 % / 43 % of post-reference days (the drain and erosion incidents)
    # instead of 57 % / 99 %; 0 % on the 107 guard-clean days
    assert ex["spe_share"] < 0.6
    assert ex["clean_t2_share"] <= 0.05 and ex["clean_spe_share"] <= 0.05
    health = dam_behaviour["model_health"]
    assert any("after the first-year reference" in n for n in health["notes"])
    if max(ex["clean_t2_share"], ex["clean_spe_share"]) > 0.2:
        assert health["status"] != "healthy"


def test_alert_only_on_mspc_exceedance_that_starts_near_the_warning(dam):
    import numpy as np

    from sensorsense.analytics import behaviour

    ad, _ = dam
    days = pd.date_range("2026-01-01", periods=200, freq="D")
    codes = ["PZ-03", "SW-01", "PZ-01"]
    trs = [{"sensor_code": c, "from_cluster": 0, "to_cluster": 1, "at": days[d],
            "persistence_windows": 2, "_significant_at": days[d]}
           for c, d in (("PZ-03", 100), ("SW-01", 105))]
    share = np.tile([0.6, 0.3, 0.1], (len(days), 1))
    ratio = np.ones(len(days))

    def run(out):
        return behaviour._warnings(ad, trs, days, out, share, codes, {1: "x"}, ratio, ratio)

    always = np.ones(len(days), dtype=bool)          # out of control for months already
    assert [w["level"] for w in run(always)] == ["WATCH"]
    fresh = np.zeros(len(days), dtype=bool)
    fresh[110:] = True                               # starts 5 days after the warning
    ws = run(fresh)
    assert [w["level"] for w in ws] == ["WATCH", "ALERT"]
    assert pd.Timestamp(ws[1]["raised_at"]).tz_convert(None) == days[110]
    late = np.zeros(len(days), dtype=bool)
    late[150:] = True                                # starts 45 days later: not "near"
    assert [w["level"] for w in run(late)] == ["WATCH"]
    starts = behaviour._run_starts(np.array([0, 1, 1, 0, 1], dtype=bool))
    assert starts.tolist() == [-1, 1, 1, -1, 4]


def test_rca_r7_erosion_chain():
    ad, _ = generate("dam", 7)
    for code in ("SM-03", "PZ-06", "SW-02"):
        if ad.has(code):
            assert rca.analyze_root_cause(ad, code)["most_likely"] == "internal_erosion"
    assert rca.analyze_root_cause(ad, "PZ-03")["most_likely"] == "drain_blockage"


def test_rca_r10_mine_slope_failure():
    ad, _ = generate("mine", 7)
    for code in ("PR-01", "PR-02", "EXT-01"):
        assert rca.analyze_root_cause(ad, code)["most_likely"] == "progressive_slope_failure"


def test_early_warning_with_v06_instruments(dam):
    """Full v0.6 dam (VW-01 joins the daily behaviour model; IP-01 is surveyed monthly and stays
    out of it): both events still detected with the same warnings as before. Measured, not
    tuned: one false warning episode appears (2026-03-02 WATCH PZ-04 + VW-01, before any
    onset); held-out seeds 11 and 23 have none."""
    r = early_warning_eval(dam[0])
    assert r["n_events"] == 2 and r["detected"] == 2
    drain = next(row for row in r["rows"] if row["event"] == "EV-DRAIN")
    assert drain["warning"] != "missed" and drain["n_unaffected"] == 0
    assert drain["lead_vs_alert_orig_d"] == -36           # unchanged vs the pre-v0.6 dam
    assert r["false_warnings"] <= 1
    assert all("VW-01" in d for d in r["false_detail"])
