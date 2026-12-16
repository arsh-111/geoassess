import warnings

import pytest

from sensorsense.validation.analytics import generate

warnings.filterwarnings("ignore", category=FutureWarning)


@pytest.fixture(scope="session")
def dam():
    """Synthetic dam, development seed 7: (AssetData, GeneratedAsset)."""
    return generate("dam", 7)


@pytest.fixture(scope="session")
def dam_behaviour(dam):
    from sensorsense.analytics import behaviour

    return behaviour.assess(dam[0])


V06_CODES = {"BP-01", "IP-01", "VW-01"}


@pytest.fixture(scope="session")
def dam_pre_v06(dam):
    """The same dam without the three v0.6 reduction-layer instruments (BP-01, IP-01, VW-01):
    the pre-v0.6 instruments' behaviour snapshots are asserted on it, so they keep guarding the
    original numbers exactly while the full dam gains new instruments."""
    from dataclasses import replace

    from sensorsense.analytics.accessor import AssetData

    gen = dam[1]
    events = []
    for e in gen.events:
        cause = {c: h for c, h in e.expected_cause.items() if c not in V06_CODES}
        if e.expected_cause and not cause:
            continue
        onsets = {c: t for c, t in (e.sensor_onsets or {}).items() if c not in V06_CODES}
        events.append(replace(e, expected_cause=cause, sensor_onsets=onsets))
    g = replace(gen, sensors=[s for s in gen.sensors if s.code not in V06_CODES],
                readings={c: v for c, v in gen.readings.items() if c not in V06_CODES},
                events=events, profile_surveys={}, raw_units={}, calibrations={},
                reduction_truth={},
                true_lag_hours={k: v for k, v in gen.true_lag_hours.items()
                                if k[0] not in V06_CODES})
    return AssetData.from_generated(g, "dam-7"), g


@pytest.fixture(scope="session")
def dam_pre_v06_behaviour(dam_pre_v06):
    from sensorsense.analytics import behaviour

    return behaviour.assess(dam_pre_v06[0])
