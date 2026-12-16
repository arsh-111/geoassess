"""TARP plans and design envelopes of the synthetic assets (v0.6 Phase 2, tarp-escalation skill).

How the design data is derived (the same rule on every asset, see ``scenario.tarp``):

* **Design case.** The scenario's deterministic response model run on the asset's loads
  *without any incident* and without measurement noise: the designer's prediction for a
  healthy structure (seasons, reservoir/lake operation, construction stages, creep), with the
  extreme storm / flood / heat wave of the record included as the design extreme load case.
* **Design envelope.** Time basis: expected = 7-day centred mean of the design case at daily
  points; band = max(``band_min``, 1.1 x the largest deviation of the design case from it).
  Load basis (dam piezometers vs reservoir level): expected = linear head transfer fitted to
  the design case on the first year (the steady-state ratio a seepage FEM gives); band =
  max(``band_min``, 1.1 x the largest residual over the whole design case, i.e. the transient
  lag and the 180 mm storm). The design case therefore lies inside its envelope.
* **TARP thresholds.** Amber / Red / Black value triggers sit beyond the design-case extreme
  by an engineering margin (instrument resolution and noise, the size of a meaningful
  change), rounded outward to ``step``; or at the instrument's design alert level, which must
  lie beyond the design-case extreme; or "outside the design envelope by >= m"
  (``envelope_margin``) where the structure's response depends strongly on the construction
  stage or the reservoir level. Rate triggers use max(an engineering rate, 1.5 x the
  design-case maximum rate). ``engine.finish_bundle`` refuses any plan that leaves Green on
  the design case, so the extreme storm stays Green by physics on every seed.
* **Truth.** ``tarp_truth`` = crossings of the true (noise-free) signal, i.e. the design-case
  response plus the structural incidents (instrument and telemetry faults excluded).

Thresholds come from the physics only, never from the analytics output. The margins were chosen
from the instrument noise and the size of the structural signals in the true response.
"""

from __future__ import annotations

from .tarp import LevelRule as L
from .tarp import TarpSpec as S


# --------------------------------------------------------------------------- level texts
def _levels(roles: tuple[str, str, str], times: tuple[float, float, float],
            chains: tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]],
            actions: tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]) -> dict:
    return {name: dict(role=r, response_time_h=t, escalation=c, actions=a)
            for name, r, t, c, a in zip(("Amber", "Red", "Black"), roles, times, chains,
                                        actions, strict=True)}


DAM_LV = _levels(
    ("Dam surveillance engineer", "Dam safety engineer (engineer of record)",
     "Dam owner emergency coordinator"),
    (24.0, 6.0, 1.0),
    (("Dam safety engineer (engineer of record)", "Dam owner representative"),
     ("Dam owner representative", "Dam owner emergency coordinator"),
     ("Regulator duty officer",)),
    (("Check the reading against the neighbouring instruments and the reservoir record.",
      "Visual inspection of the downstream face, toe and drains within 24 h.",
      "Raise the reading frequency of the zone to hourly review; report to the engineer."),
     ("Engineer of record reviews the data and inspects the dam the same day.",
      "Measure every seepage outlet and check turbidity; inspect drains for blockage.",
      "Prepare a reservoir drawdown plan and notify the dam owner."),
     ("Activate the emergency action plan; start controlled reservoir drawdown.",
      "Alert downstream civil protection and keep the dam under continuous watch.",
      "Mobilise emergency works (filters, berms) under the engineer's direction.")))

MINE_LV = _levels(
    ("Pit geotechnical engineer", "Senior geotechnical engineer", "Mine manager"),
    (12.0, 2.0, 0.5),
    (("Senior geotechnical engineer", "Mine manager"),
     ("Mine manager", "Registered manager / site senior executive"),
     ("Registered manager / site senior executive",)),
    (("Inspect the wall sector and the benches above for tension cracks.",
      "Increase prism / radar scan frequency for the sector; compare with blasting and rain.",
      "Brief the shift supervisors; keep the catch benches clean."),
     ("Restrict access below the affected sector to essential, escorted work.",
      "Stop blasting near the sector; check depressurisation drains and pumps.",
      "Run an inverse-velocity forecast of failure time and review it every shift."),
     ("Evacuate the pit below and beside the sector; barricade the crest.",
      "Stop all work in the exclusion zone until the senior engineer clears it.",
      "Notify the regulator as required and start the slope failure response plan.")))

LAKE_LV = _levels(
    ("Embankment inspector", "Geotechnical engineer", "Asset owner duty manager"),
    (24.0, 8.0, 2.0),
    (("Geotechnical engineer", "Asset owner duty manager"),
     ("Asset owner duty manager", "Civil protection liaison"),
     ("Civil protection liaison",)),
    (("Walk the shoreline embankment and slope; photograph cracks, wet spots and seepage.",
      "Check for leaking mains or drains upslope; compare with the lake level record.",
      "Read the zone's instruments daily."),
     ("Geotechnical engineer inspects and decides on load reduction (lake level, traffic).",
      "Close the shoreline path at the affected section; set out survey targets.",
      "Arrange emergency drainage or isolate the leaking source."),
     ("Close the area and the road at the crest; evacuate the affected properties.",
      "Lower the lake level through the outlet where possible.",
      "Mobilise emergency stabilisation (toe berm, drainage) and inform civil protection.")))

METRO_LV = _levels(
    ("Site monitoring engineer", "Temporary works designer", "Project director"),
    (12.0, 4.0, 1.0),
    (("Temporary works designer", "Project director"),
     ("Project director", "Client's engineer and building owner"),
     ("Client's engineer and building owner",)),
    (("Verify the reading (manual check survey) and compare with the excavation stage.",
      "Inspect the wall, struts and the adjacent building for cracks.",
      "Increase the reading frequency of the section; inform the designer."),
     ("Stop excavation in the affected bay until the designer has reviewed the data.",
      "Check strut preload and the dewatering system; look for wall joint leaks.",
      "Prepare the contingency measures (extra struts, grouting, recharge wells)."),
     ("Stop all excavation; implement the contingency (backfill, extra struts, recharge).",
      "Inform the building owner and the client; consider evacuating the building.",
      "Daily meetings of the designer, contractor and client until stable.")))

AIRPORT_LV = _levels(
    ("Airside pavement engineer", "Airport operations duty manager", "Airport director"),
    (48.0, 12.0, 2.0),
    (("Airport operations duty manager", "Airport director"),
     ("Airport director", "Aviation authority liaison"),
     ("Aviation authority liaison",)),
    (("Check the runway surface profile and drainage at the location within 48 h.",
      "Compare with aircraft movements and groundwater; increase survey frequency.",
      "Report to the pavement engineer for review."),
     ("Inspect the runway section with a profilometer; assess the roughness index.",
      "Restrict heavy aircraft or shift touchdown if the profile is out of tolerance.",
      "Plan subgrade investigation and repair (grouting, overlay)."),
     ("Close the runway section; issue a NOTAM.",
      "Emergency repair of the pavement before reopening.",
      "Inform the aviation authority.")))


def _r(lv: dict, name: str, **kw) -> L:
    base = lv[name]
    return L(actions=tuple(base["actions"]), role=base["role"],
             response_time_h=base["response_time_h"], escalation=tuple(base["escalation"]),
             **kw)


# --------------------------------------------------------------------------- dam
A, R_, B = "Amber", "Red", "Black"
DAM: list[S] = [
    # EV-DRAIN: drain clogging (seepage falls, shell head rises, slope creeps)
    S("PZ-03", "up", 1.0, band_min=3.0,
      amber=_r(DAM_LV, A, margin=2.0, basis="envelope_margin", persistence_h=24),
      red=_r(DAM_LV, R_, value=100.0, persistence_h=12),
      note="downstream shell head vs its design prediction (240 h reservoir lag makes a "
           "load envelope too wide to see the clogging early)"),
    S("PZ-04", "up", 1.0, envelope="load", load_driver="water_level", band_min=3.0,
      amber=_r(DAM_LV, A, margin=3.0, basis="envelope_margin", persistence_h=24),
      red=_r(DAM_LV, R_, value=310.0, persistence_h=12),
      note="foundation: only a weak echo of the clogging"),
    S("SW-01", "down", 0.5, band_min=0.5,
      amber=_r(DAM_LV, A, margin=0.5, basis="envelope_margin", persistence_h=24),
      red=_r(DAM_LV, R_, margin=1.5, basis="envelope_margin", persistence_h=24),
      note="toe drain flow below the design envelope = clogging"),
    S("IN-02", "up", 0.1, band_min=0.2,
      amber=_r(DAM_LV, A, margin=0.6, persistence_h=24),
      red=_r(DAM_LV, R_, margin=1.1, persistence_h=24)),
    S("IP-01", "up", 0.5, band_min=0.5,
      amber=_r(DAM_LV, A, margin=2.0, persistence_h=0),
      red=_r(DAM_LV, R_, margin=6.0, persistence_h=0),
      note="monthly surveys: evaluated at the survey times, no persistence"),
    # EV-EROSION: internal erosion at the right-abutment contact
    S("SM-03", "up", 0.5, band_min=1.0,
      amber=_r(DAM_LV, A, margin=2.0, basis="envelope_margin", persistence_h=48),
      red=_r(DAM_LV, R_, margin=5.0, basis="envelope_margin", persistence_h=48)),
    S("SW-02", "up", 0.5, band_min=0.3,
      amber=_r(DAM_LV, A, margin=1.5, rate=0.2, rate_window_days=7, rate_persistence_h=24),
      red=_r(DAM_LV, R_, value=8.0, persistence_h=12)),
    S("PZ-06", "up", 1.0, band_min=2.0,
      amber=_r(DAM_LV, A, margin=6.0, persistence_h=12),
      red=_r(DAM_LV, R_, margin=11.0, persistence_h=12)),
    S("GN-01", "up", 1.0, band_min=2.0, rate_step=0.1,
      amber=_r(DAM_LV, A, margin=5.0, persistence_h=24, rate=0.6, rate_window_days=7),
      red=_r(DAM_LV, R_, margin=12.0, persistence_h=24, rate=1.2, rate_window_days=7),
      black=_r(DAM_LV, B, value=40.0, persistence_h=6, rate=1.5, rate_window_days=7,
               rate_persistence_h=24),
      note="crest displacement: accelerating movement = Black"),
    # negative controls (no incident)
    S("PZ-01", "up", 1.0, envelope="load", load_driver="water_level", band_min=3.0,
      amber=_r(DAM_LV, A, margin=10.0, persistence_h=12),
      red=_r(DAM_LV, R_, value=320.0, persistence_h=12), control=True,
      note="upstream shell: follows the reservoir (load envelope)"),
    S("CM-01", "up", 0.1, band_min=0.2,
      amber=_r(DAM_LV, A, margin=0.8, persistence_h=24),
      red=_r(DAM_LV, R_, value=6.0, persistence_h=24), control=True),
]

# --------------------------------------------------------------------------- mine
_PR = dict(rate_window_days=7, rate_persistence_h=24)
MINE: list[S] = [
    # EV-SLOPE: north wall progressive failure (inverse velocity)
    S("PZ-03", "up", 1.0, band_min=3.0,
      amber=_r(MINE_LV, A, margin=8.0, persistence_h=12),
      red=_r(MINE_LV, R_, margin=14.0, persistence_h=12)),
    S("EXT-01", "up", 1.0, band_min=0.5,
      amber=_r(MINE_LV, A, margin=4.0, persistence_h=12, rate=0.2, **_PR),
      red=_r(MINE_LV, R_, margin=10.0, persistence_h=12, rate=0.4, **_PR)),
    S("PR-01", "up", 1.0, band_min=3.0,
      amber=_r(MINE_LV, A, margin=8.0, persistence_h=12, rate=0.3, **_PR),
      red=_r(MINE_LV, R_, margin=18.0, persistence_h=12, rate=0.6, **_PR),
      black=_r(MINE_LV, B, value=60.0, persistence_h=6, rate=0.9, **_PR),
      note="upper bench prism: Black on accelerating velocity"),
    S("PR-02", "up", 1.0, band_min=3.0,
      amber=_r(MINE_LV, A, margin=8.0, persistence_h=12, rate=0.3, **_PR),
      red=_r(MINE_LV, R_, margin=16.0, persistence_h=12, rate=0.6, **_PR),
      black=_r(MINE_LV, B, value=60.0, persistence_h=6, rate=0.9, **_PR)),
    S("GN-01", "up", 1.0, band_min=3.0,
      amber=_r(MINE_LV, A, margin=6.0, persistence_h=12, rate=0.25, **_PR),
      red=_r(MINE_LV, R_, margin=12.0, persistence_h=12, rate=0.5, **_PR)),
    S("IN-01", "up", 0.5, band_min=0.5,
      amber=_r(MINE_LV, A, margin=3.0, persistence_h=12, rate=0.15, **_PR),
      red=_r(MINE_LV, R_, margin=6.0, persistence_h=12, rate=0.3, **_PR)),
    # EV-DEWATER: pump failure (west field, then east)
    S("SP-01", "up", 0.5, band_min=0.5,
      amber=_r(MINE_LV, A, margin=4.0, persistence_h=6),
      red=_r(MINE_LV, R_, value=345.0, persistence_h=6)),
    S("SP-02", "up", 0.5, band_min=0.5,
      amber=_r(MINE_LV, A, margin=4.0, persistence_h=6),
      red=_r(MINE_LV, R_, value=343.0, persistence_h=6)),
    S("PZ-02", "up", 1.0, band_min=3.0,
      amber=_r(MINE_LV, A, margin=15.0, persistence_h=12),
      red=_r(MINE_LV, R_, value=300.0, persistence_h=12)),
    # negative control
    S("PR-03", "up", 1.0, band_min=3.0,
      amber=_r(MINE_LV, A, margin=8.0, persistence_h=12, rate=0.3, **_PR),
      red=_r(MINE_LV, R_, margin=16.0, persistence_h=12, rate=0.6, **_PR), control=True),
]

# --------------------------------------------------------------------------- lake
LAKE: list[S] = [
    # EV-SLOPE: leaking main recharges the west slope
    S("PZ-05", "up", 1.0, band_min=2.0,
      amber=_r(LAKE_LV, A, margin=8.0, persistence_h=12),
      red=_r(LAKE_LV, R_, margin=20.0, persistence_h=12)),
    S("IN-02", "up", 0.5, band_min=0.3,
      amber=_r(LAKE_LV, A, margin=2.0, persistence_h=24, rate=0.05, rate_window_days=7),
      red=_r(LAKE_LV, R_, margin=5.0, persistence_h=24), rate_step=0.01),
    S("IN-01", "up", 0.5, band_min=0.3,
      amber=_r(LAKE_LV, A, margin=2.0, persistence_h=24),
      red=_r(LAKE_LV, R_, margin=4.5, persistence_h=24)),
    S("GN-01", "up", 1.0, band_min=2.0,
      amber=_r(LAKE_LV, A, margin=3.0, persistence_h=24),
      red=_r(LAKE_LV, R_, margin=5.0, persistence_h=24)),
    # EV-EROSION: internal erosion along a root hole
    S("SW-01", "up", 0.5, band_min=0.3,
      amber=_r(LAKE_LV, A, margin=1.0, persistence_h=12),
      red=_r(LAKE_LV, R_, margin=2.5, persistence_h=12)),
    S("PZ-03", "up", 0.5, band_min=1.0,
      amber=_r(LAKE_LV, A, margin=2.0, persistence_h=12),
      red=_r(LAKE_LV, R_, margin=3.5, persistence_h=12)),
    S("SP-01", "up", 0.05, band_min=0.05,
      amber=_r(LAKE_LV, A, margin=0.2, persistence_h=12),
      red=_r(LAKE_LV, R_, margin=0.4, persistence_h=12)),
    # negative control
    S("PZ-01", "up", 1.0, band_min=2.0,
      amber=_r(LAKE_LV, A, margin=3.0, persistence_h=12),
      red=_r(LAKE_LV, R_, margin=8.0, persistence_h=12), control=True),
]

# --------------------------------------------------------------------------- metro station
METRO: list[S] = [
    # EV-OVERDIG during construction: compared with the staged design prediction
    S("IN-01", "up", 1.0, band_min=1.5,
      amber=_r(METRO_LV, A, margin=3.0, basis="envelope_margin", persistence_h=12),
      red=_r(METRO_LV, R_, margin=8.0, basis="envelope_margin", persistence_h=12),
      note="wall deflection vs the staged design prediction"),
    S("SG-01", "up", 10.0, band_min=40.0,
      amber=_r(METRO_LV, A, margin=40.0, basis="envelope_margin", persistence_h=12),
      red=_r(METRO_LV, R_, value=720.0, persistence_h=6),
      note="Red at the strut connection capacity; the 600 microstrain alert level is "
           "inside the thermal design envelope of the stage-4 strut"),
    S("ST-01", "down", 1.0, band_min=1.5, rate_step=0.05,
      amber=_r(METRO_LV, A, margin=3.0, basis="envelope_margin", persistence_h=24,
               rate=0.25, rate_window_days=7),
      red=_r(METRO_LV, R_, value=-25.0, persistence_h=24)),
    # EV-LEAK: wall joint leak, drawdown and settlement
    S("SP-01", "down", 0.25, band_min=0.2, rate_step=0.01,
      amber=_r(METRO_LV, A, margin=0.75, persistence_h=12, rate=0.08, rate_window_days=7),
      red=_r(METRO_LV, R_, value=19.0, persistence_h=12)),
    S("ST-02", "down", 1.0, band_min=1.5,
      amber=_r(METRO_LV, A, margin=3.0, persistence_h=24),
      red=_r(METRO_LV, R_, margin=5.0, persistence_h=24)),
    S("TM-01", "up", 0.05, band_min=0.03,
      amber=_r(METRO_LV, A, margin=0.08, persistence_h=24),
      red=_r(METRO_LV, R_, value=0.6, persistence_h=24)),
    # negative controls
    S("IN-02", "up", 1.0, band_min=1.5,
      amber=_r(METRO_LV, A, margin=3.0, basis="envelope_margin", persistence_h=12),
      red=_r(METRO_LV, R_, value=30.0, persistence_h=12), control=True),
    S("CV-01", "down", 0.5, band_min=0.3,
      amber=_r(METRO_LV, A, margin=1.5, persistence_h=24),
      red=_r(METRO_LV, R_, value=-8.0, persistence_h=24), control=True),
]

# --------------------------------------------------------------------------- airport
_ST = dict(rate_window_days=14, rate_persistence_h=48)
AIRPORT: list[S] = [
    # EV-SUBGRADE: softening over the soft clay pocket
    S("PZ-02", "up", 1.0, band_min=1.5,
      amber=_r(AIRPORT_LV, A, margin=3.0, basis="envelope_margin", persistence_h=24),
      red=_r(AIRPORT_LV, R_, margin=8.0, basis="envelope_margin", persistence_h=24)),
    S("ST-03", "down", 1.0, band_min=1.5,
      amber=_r(AIRPORT_LV, A, margin=3.0, persistence_h=24, rate=0.15, **_ST),
      red=_r(AIRPORT_LV, R_, margin=14.0, persistence_h=24, rate=0.25, **_ST),
      black=_r(AIRPORT_LV, B, value=-40.0, persistence_h=24)),
    S("ST-04", "down", 1.0, band_min=1.5,
      amber=_r(AIRPORT_LV, A, margin=3.0, persistence_h=24, rate=0.15, **_ST),
      red=_r(AIRPORT_LV, R_, margin=14.0, persistence_h=24, rate=0.25, **_ST),
      black=_r(AIRPORT_LV, B, value=-40.0, persistence_h=24)),
    # negative controls
    S("ST-02", "down", 1.0, band_min=1.5,
      amber=_r(AIRPORT_LV, A, margin=3.0, persistence_h=24, rate=0.15, **_ST),
      red=_r(AIRPORT_LV, R_, margin=14.0, persistence_h=24, rate=0.25, **_ST),
      control=True),
    S("PZ-01", "up", 1.0, band_min=1.5,
      amber=_r(AIRPORT_LV, A, margin=4.0, persistence_h=24),
      red=_r(AIRPORT_LV, R_, margin=8.0, persistence_h=24), control=True),
]

BY_ASSET: dict[str, list[S]] = {"dam": DAM, "mine": MINE, "lake": LAKE,
                                "metro_station": METRO, "airport": AIRPORT,
                                "tailings": DAM}       # same embankment instruments
