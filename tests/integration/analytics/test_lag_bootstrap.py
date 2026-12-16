"""Lag bootstrap on the synthetic dam: fixed counts and reproducible intervals."""


from sensorsense.analytics import lag


def test_lag_bootstrap_counts_are_fixed(dam):
    ad, _ = dam
    res = lag.analyze_lag(ad, "PZ-01", "water_level")
    counts = {m: v.get("n_bootstrap") for m, v in res["methods"].items()}
    assert counts == lag.BOOT_N
    assert counts["ccf"] >= 100 and counts["granger"] >= 100
    # reproducible: a fresh computation gives the same intervals
    again = lag._analyze(ad, "PZ-01", "water_level")
    assert again["methods"] == res["methods"]
    assert again["consensus_ci_hours"] == res["consensus_ci_hours"]
