"""What-if driver scenarios (analytics/whatif.py) on the synthetic dam, dev seed 7."""

import pandas as pd
import pytest

from sensorsense.analytics import health, tarp, whatif


def _pz(dam):
    ad, _ = dam
    return next(c for c in ad.list_codes(include_drivers=False) if c.startswith("PZ-"))


def test_zero_adjustment_reproduces_baseline(dam):
    ad, _ = dam
    code = _pz(dam)
    r = whatif.simulate(ad, code, [{"driver": "water_level", "mode": "offset", "value": 0.0}],
                        days=20)
    assert len(r["points"]) == 20
    for p in r["points"]:
        assert p["scenario"] == pytest.approx(p["baseline"])
        assert p["lower"] < p["scenario"] < p["upper"]
    widths = [p["upper"] - p["lower"] for p in r["points"]]
    assert widths == sorted(widths)                     # never narrower further ahead
    last = ad.as_series(code, "D").dropna().index[-1]
    assert r["points"][0]["timestamp"] == last + pd.Timedelta(days=1)


def test_reservoir_rise_raises_pore_pressure_and_matches_history_on_past_window(dam):
    ad, _ = dam
    code = _pz(dam)
    up = whatif.simulate(ad, code, [{"driver": "water_level", "mode": "offset", "value": 3.0,
                                     "ramp": True}], days=30)
    gain = up["points"][-1]["scenario"] - up["points"][-1]["baseline"]
    assert gain > 0                                     # hydrostatic response
    assert up["points"][0]["scenario"] - up["points"][0]["baseline"] < gain   # ramped in
    # a past window with no adjustment tracks the recorded readings within the interval
    obs = ad.as_series(code, "D").dropna()
    start = obs.index[200]
    past = whatif.simulate(ad, code, [{"driver": "water_level", "mode": "scale", "value": 1.0}],
                           days=30, start=start)
    inside = sum(p["lower"] <= obs.get(p["timestamp"], float("nan")) <= p["upper"]
                 for p in past["points"])
    assert inside >= 20


def test_caveats_and_errors(dam):
    ad, _ = dam
    code = _pz(dam)
    r = whatif.simulate(ad, code, [{"driver": "temperature", "mode": "offset", "value": 10.0},
                                   {"driver": "water_level", "mode": "offset", "value": 500.0}],
                        days=5)
    text = " ".join(r["caveats"])
    assert "no temperature term" in text and "outside its recorded range" in text
    with pytest.raises(ValueError):
        whatif.simulate(ad, code, [{"driver": "traffic", "mode": "offset", "value": 1.0}])
    with pytest.raises(ValueError):
        whatif.simulate(ad, "RG-01" if ad.has("RG-01") else ad.driver_sensors["rainfall"],
                        [{"driver": "rainfall", "mode": "offset", "value": 1.0}])


def test_tarp_levels_on_scenario(dam):
    ad, _ = dam
    code = _pz(dam)
    obs = ad.as_series(code, "D").dropna()
    level = float(obs.iloc[-30:].mean())
    plan = tarp.default_plan(amber=level + 1e-6, red=level + 1e6)
    r = whatif.simulate(ad, code, [{"driver": "water_level", "mode": "offset", "value": 5.0}],
                        days=10, plan=plan, tarp_eval=tarp.evaluate_tarp)
    assert r["peak_tarp_level"] == "Amber"
    assert all(p["tarp_level"] in {"Green", "Amber"} for p in r["points"])
    assert isinstance(r["exceeds_alert_level"], bool)
    assert health.normal_level(ad, code) is not None
