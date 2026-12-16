"""Round 2: structural incidents evolve with staggered precursor onsets (``sensor_onsets``).

For every template and every structural incident: >= 3 instruments of >= 2 kinds with distinct
onsets spread over days; the injected deviation is zero before each onset and clearly above
the instrument noise after it (checked against the same run without incidents); unaffected
instruments in other zones are untouched (negatives for early-warning scoring).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sensorsense.scenario.registry import get_template

from .scenario_helpers import SEED, generated

D = pd.Timedelta(days=1)
_RUNS: dict[str, tuple] = {}


def runs(asset_type: str):
    """(index, with incidents, clean) hourly series, cached."""
    if asset_type not in _RUNS:
        tpl = get_template(asset_type)
        index, dirty = tpl.simulate_series(SEED, with_incidents=True)
        _, clean = tpl.simulate_series(SEED, with_incidents=False)
        _RUNS[asset_type] = (index, dirty, clean)
    return _RUNS[asset_type]


def structural(asset):
    return [e for e in asset.events if e.category == "structural" and e.expected_cause]


def noise_level(x: np.ndarray) -> float:
    d = np.diff(x[~np.isnan(x)])
    return float(1.4826 * np.median(np.abs(d - np.median(d))) / np.sqrt(2)) + 1e-9


def test_every_structural_incident_has_staggered_onsets(asset_type):
    asset, _ = generated(asset_type)
    kinds = {s.code: s.kind for s in asset.sensors}
    events = structural(asset)
    assert events
    for ev in events:
        on = ev.sensor_onsets
        assert set(on) == set(ev.expected_cause), ev.event_id
        assert len(on) >= 3, ev.event_id
        assert len({kinds[c] for c in on}) >= 2, ev.event_id
        times = sorted(on.values())
        assert len(set(times)) == len(times), f"{ev.event_id}: onsets not staggered"
        assert times[-1] - times[0] >= 3 * D, ev.event_id
        assert min(times) >= ev.start
        assert all(ts.minute == 0 and ts.second == 0 for ts in times)


def test_series_match_generated_readings(asset_type):
    asset, _ = generated(asset_type)
    index, dirty, _ = runs(asset_type)
    for code, frame in asset.readings.items():
        ref = pd.Series(np.round(dirty[code], 3), index=index).dropna()
        if len(frame) < len(ref):   # profile instruments: readings on the survey dates only
            ref = ref.reindex(pd.DatetimeIndex(frame["timestamp"]))
        assert np.allclose(frame["value"].to_numpy(), ref.to_numpy()), code


def test_deviation_starts_at_the_onset(asset_type):
    asset, _ = generated(asset_type)
    index, dirty, clean = runs(asset_type)
    for ev in structural(asset):
        for code, onset in ev.sensor_onsets.items():
            diff = dirty[code] - clean[code]
            ok = ~np.isnan(diff)
            pre = ok & (index >= onset - 5 * D) & (index < onset)
            if pre.any():
                level = diff[pre]
                # (tails of an earlier, different incident are far below the noise)
                assert np.ptp(level) < 0.1 * noise_level(clean[code]), \
                    f"{ev.event_id} {code}: moves before onset"
                base = float(level[-1])
            else:
                base = 0.0
            post = ok & (index >= onset) & (index <= onset + 120 * D)
            dev = np.max(np.abs(diff[post] - base))
            assert dev > 4 * noise_level(clean[code]), f"{ev.event_id} {code}: too weak"


def test_onsets_ordered_like_real_failures():
    order = {
        ("dam", "EV-EROSION"): ["SM-03", "SW-02", "PZ-06", "GN-01"],
        ("dam", "EV-DRAIN"): ["SW-01", "PZ-03", "IP-01", "PZ-04", "IN-02"],
        ("mine", "EV-SLOPE"): ["PZ-03", "EXT-01", "PR-02", "PR-01", "GN-01", "IN-01"],
        ("lake", "EV-SLOPE"): ["PZ-05", "IN-02", "IN-01", "GN-01"],
        ("metro_station", "EV-LEAK"): ["SP-01", "ST-01", "ST-02", "TM-01"],
        ("airport", "EV-SUBGRADE"): ["PZ-02", "ST-03", "ST-04"],
    }
    for (asset_type, event_id), codes in order.items():
        asset, _ = generated(asset_type)
        ev = next(e for e in asset.events if e.event_id == event_id)
        times = [ev.sensor_onsets[c] for c in codes]
        assert times == sorted(times), (asset_type, event_id)


def test_dam_internal_erosion_sequence():
    """The user's headline example: face moisture -> seepage -> piezometer -> displacement."""
    asset, _ = generated("dam")
    kinds = {s.code: s.kind for s in asset.sensors}
    ev = next(e for e in asset.events if e.event_id == "EV-EROSION")
    seq = sorted(ev.sensor_onsets, key=ev.sensor_onsets.get)
    assert [kinds[c] for c in seq] == ["soil_moisture", "seepage_weir", "piezometer", "gnss"]
    gaps = np.diff([ev.sensor_onsets[c] for c in seq]) / D
    assert all(g >= 7 for g in gaps)
    assert ev.expected_cause["SW-02"] == "internal_erosion"
    # still developing at the end of the record (the early-warning demo case)
    index, dirty, clean = runs("dam")
    assert np.nanmax(dirty["SW-02"][-24:]) > 8.0       # above the weir's alert level


def test_unaffected_instruments_in_other_zones_are_negatives(asset_type):
    asset, _ = generated(asset_type)
    index, dirty, clean = runs(asset_type)
    zone = {s.code: s.zone for s in asset.sensors}
    affected = {c for e in asset.events for c in e.expected_cause}
    negatives = [s.code for s in asset.sensors if s.role == "response" and s.code not in affected]
    for ev in structural(asset):
        zones = {zone[c] for c in ev.sensor_onsets}
        others = [c for c in negatives if zone[c] not in zones]
        assert others, ev.event_id
    for code in negatives:   # telemetry gaps only remove rows (NaN), nothing else changes
        diff = dirty[code] - clean[code]
        assert np.nanmax(np.abs(diff)) < 1e-9, code


@pytest.mark.parametrize("asset_type", ["dam", "mine"])
def test_new_precursor_instruments_appended_without_changing_others(asset_type):
    """New round-2 instruments are appended last, so the clean data of the round-1
    instruments does not depend on them (same random draws)."""
    asset, _ = generated(asset_type)
    codes = [s.code for s in asset.sensors]
    new = {"dam": ["SM-03", "SW-02", "PZ-06"], "mine": ["PZ-03"]}[asset_type]
    v06 = {"dam": ["BP-01", "IP-01", "VW-01"]}.get(asset_type, [])   # appended after them
    assert codes[len(codes) - len(v06) - len(new): len(codes) - len(v06)] == new
    assert codes[len(codes) - len(v06):] == v06
