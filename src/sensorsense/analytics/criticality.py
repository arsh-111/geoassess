"""Zone criticality index (v0.8): one 0-100 score per zone from the zone states it already has.

A transparent weighted sum of four parts, each scaled to 0..1 and reported with the score so the
reader sees why a zone ranks high. It *ranks* zones for attention; it is not a probability, it
does not replace either signal (both stay shown on their own), and the weights are a reasoned
default, not fitted or validated against failures:

    design       0.40   highest TARP rank in the zone / top rank of its plan
    statistical  0.25   worst status: OK 0, UNKNOWN 0.25 (no evidence), WATCH 0.5, ALERT 1
    departure    0.20   largest |30-day residual z| / 6, capped at 1 (3 sigma = 0.5)
    shift        0.15   share of the zone's instruments with an adaptive early-warning alarm

Bands: < 25 low, < 50 moderate, < 75 high, else critical.
"""

from __future__ import annotations

WEIGHTS = {"design": 0.40, "statistical": 0.25, "departure": 0.20, "shift": 0.15}
STATUS_SCORE = {"OK": 0.0, "UNKNOWN": 0.25, "WATCH": 0.5, "ALERT": 1.0}
Z_FULL = 6.0
BANDS = ((25.0, "low"), (50.0, "moderate"), (75.0, "high"))


def band(score: float) -> str:
    return next((name for limit, name in BANDS if score < limit), "critical")


def zone_criticality(statistical: str, design_rank: int | None, top_rank: int | None,
                     max_abs_z: float | None, n_shift: int, n_instruments: int) -> dict:
    """``{"score": 0..100, "band": ..., "parts": {name: 0..1}}`` for one zone."""
    parts = {
        "design": (min(1.0, max(0.0, design_rank / top_rank))
                   if design_rank is not None and top_rank else 0.0),
        "statistical": STATUS_SCORE.get(statistical, 0.25),
        "departure": min(1.0, abs(max_abs_z) / Z_FULL) if max_abs_z is not None else 0.0,
        "shift": n_shift / n_instruments if n_instruments else 0.0,
    }
    score = round(100.0 * sum(WEIGHTS[k] * v for k, v in parts.items()), 1)
    return {"score": score, "band": band(score),
            "parts": {k: round(v, 3) for k, v in parts.items()}}
