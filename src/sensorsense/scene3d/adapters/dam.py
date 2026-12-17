"""Dam adapter: the realistic site of the dam template, derived from ``scenario.layout``.

The layout (crest level and length, slopes, valley profile, instrument locations) stays the
single source of truth: the embankment faces are exactly the design planes the simulator and
the BIM use, and the natural ground near the dam is exactly ``bim.dam.terrain_up``. What this
adapter adds is engineering detail the layout leaves open (zoning, spillway hydraulics,
crest furniture, outlet works) and the site around the dam (river, roads), all synthetic.
"""

from __future__ import annotations

import math

import numpy as np

from ...bim import dam as bim
from ...scenario import layout
from ...scenario.drivers import FOUNDATION_LEVEL, FULL_SUPPLY_LEVEL, MIN_OPERATING_LEVEL
from ...scenario.templates.dam import DamTemplate
from .. import prims as P
from ..terrain import smoothstep
from . import Site

HALF = layout.CREST_LENGTH / 2
CREST = layout.CREST_LEVEL - FOUNDATION_LEVEL            # 45
FSL = FULL_SUPPLY_LEVEL - FOUNDATION_LEVEL               # 40
MOL = MIN_OPERATING_LEVEL - FOUNDATION_LEVEL             # 24
HW = layout.CREST_WIDTH / 2
US, DS = layout.UPSTREAM_SLOPE, layout.DOWNSTREAM_SLOPE
EMBED = 1.0                     # zones reach 1 m below the foundation surface (no slivers)
SPILL_E, SPILL_HALF = 185.0, 8.0  # spillway centre (east) and inner half-width
WALL = 0.6
TOWER = (-60.0, -150.0)
VALVE_HOUSE = (-60.0, 127.0)


def base_up(station: float) -> float:
    return layout.foundation_level_at(station) - FOUNDATION_LEVEL


def natural(e: np.ndarray, n: np.ndarray, cfg: dict) -> np.ndarray:
    """``bim.dam.terrain_up`` (vectorised), with the valley widening upstream into the reservoir
    basin and narrowing into a gorge downstream - only well away from the dam."""
    w = cfg.get("valley", {})
    up_f, down_f = w.get("upstream_factor", 1.0), w.get("downstream_factor", 1.0)
    scale = (1 + (up_f - 1) * smoothstep(w.get("upstream_from", -200), w.get("upstream_to", -700), n))
    scale = scale * (1 - (1 - down_f) * smoothstep(w.get("downstream_from", 170),
                                                   w.get("downstream_to", 560), n))
    u = np.abs(e) / scale / layout.VALLEY_HALF_WIDTH
    return np.minimum(CREST * u ** 2.2, 75.0) - 0.004 * n


# ----------------------------------------------------------------------------- embankment
def _stations(a: float, b: float, step: float = 2.5) -> np.ndarray:
    count = max(2, int(math.ceil((b - a) / step)) + 1)
    return np.linspace(a, b, count)


def _ring(station: float, top: float, crest_half: float, us: float, ds: float) -> list | None:
    b = base_up(station)
    if top - b < 0.3:
        return None
    low = b - EMBED
    e = station - HALF
    return [(e, -(crest_half + us * (top - low)), low), (e, -crest_half, top),
            (e, crest_half, top), (e, crest_half + ds * (top - low), low)]


def _zone(pid: str, ranges, top, crest_half, us, ds, material, group) -> list[dict]:
    out = []
    for i, (a, b) in enumerate(ranges):
        rings = [r for st in _stations(a, b) if (r := _ring(st, top, crest_half, us, ds))]
        if len(rings) >= 2:
            out.append(P.loft(f"{pid}_{i}", rings, material, group=group))
    return out


def embankment(cfg: dict) -> list[dict]:
    """Shell (upstream riprap face, asphalt crest, downstream rockfill face), chimney filter
    and clay core, in two lofts each side of the spillway cut."""
    cut = (SPILL_E - SPILL_HALF - WALL + HALF, SPILL_E + SPILL_HALF + WALL + HALF)
    ranges = [(0.0, cut[0]), (cut[1], layout.CREST_LENGTH)]
    faces = cfg.get("faces", {})
    shell_mats = [faces.get("upstream", "riprap"), faces.get("crest", "asphalt"),
                  faces.get("downstream", "rockfill"), faces.get("downstream", "rockfill")]
    out = _zone("embankment", ranges, CREST, HW, US, DS, shell_mats, "embankment")
    out += _zone("filter", ranges, CREST - 1.5, HW, 0.4, 0.4, "filter", "filter")
    out += _zone("core", ranges, CREST - 2.0, 2.0, 0.4, 0.4, "clay", "core")
    return out


def crest_furniture(cfg: dict) -> list[dict]:
    cut_w, cut_e = SPILL_E - SPILL_HALF - WALL, SPILL_E + SPILL_HALF + WALL
    out = []
    for i, (a, b) in enumerate([(-HALF, cut_w), (cut_e, HALF)]):
        # wave (parapet) wall on the upstream edge, guard rail on the downstream edge
        out.append(P.box(f"parapet_{i}", (a, -HW, CREST - 0.3), (b, -HW + 0.4, CREST + 1.0),
                         "concrete", group="parapet"))
        out.append(P.box(f"guardrail_{i}", (a, HW - 0.42, CREST + 0.55), (b, HW - 0.3, CREST + 0.8),
                         "steel", group="guardrail"))
    spacing = cfg.get("post_spacing_m", 2.5)
    posts = [(x, HW - 0.36, CREST, 0, 0, 0, 1) for x in np.arange(-HALF + 1, HALF - 1, spacing)
             if not cut_w - 0.5 < x < cut_e + 0.5]
    out.append(P.instances("guardrail_posts", P.box("post", (-0.06, -0.06, 0), (0.06, 0.06, 0.85),
                                                    "steel"), posts, group="guardrail"))
    # weather station enclosure on the crest (host of RG-01, AT-01, BP-01)
    ws = layout.SENSOR_LOCATIONS["RG-01"]
    we, wn = ws.station - HALF, ws.offset
    out.append(P.cylinder("ws_mast", (we, wn, CREST - 0.3), 0.05, 2.3, "steel", segments=12,
                          group="weather_station"))
    out.append(P.box("ws_pad", (we - 1.6, wn - 1.6, CREST - 0.2), (we + 1.6, wn + 1.6, CREST + 0.08),
                     "concrete", group="weather_station"))
    fence = [(we + dx, wn + dy, CREST, 0, 0, 0, 1) for dx in (-1.5, 0, 1.5) for dy in (-1.5, 0, 1.5)
             if (dx, dy) != (0, 0)]
    out.append(P.instances("ws_fence", P.cylinder("fence_post", (0, 0, 0), 0.03, 1.2, "steel",
                                                  segments=8), fence, group="weather_station"))
    for k, (lo, hi) in enumerate([((we - 1.5, wn - 1.53, CREST + 1.1), (we + 1.5, wn - 1.47, CREST + 1.15)),
                                  ((we - 1.5, wn + 1.47, CREST + 1.1), (we + 1.5, wn + 1.53, CREST + 1.15)),
                                  ((we - 1.53, wn - 1.5, CREST + 1.1), (we - 1.47, wn + 1.5, CREST + 1.15)),
                                  ((we + 1.47, wn - 1.5, CREST + 1.1), (we + 1.53, wn + 1.5, CREST + 1.15))]):
        out.append(P.box(f"ws_rail_{k}", lo, hi, "steel", group="weather_station"))
    return out


# ----------------------------------------------------------------------------- spillway
def spillway_profile() -> list[tuple[float, float]]:
    """Floor top (y = north, z = up) along the spillway: approach, ogee crest (WES shape for a
    2.5 m design head), 15 % chute, stilling basin and end sill."""
    y_c, head = -9.0, 2.5
    pts = [(-48.0, 34.0), (-11.5, 34.0)]
    for t in np.linspace(0, 1, 7)[1:]:                       # upstream quarter ellipse
        a = t * math.pi / 2
        pts.append((y_c - 2.5 * math.cos(a), 34.0 + (FSL - 34.0) * math.sin(a) ** 0.6))
    for y in np.linspace(y_c, y_c + 5.5, 12)[1:]:            # downstream WES profile
        pts.append((y, FSL - 0.5 * (y - y_c) ** 1.85 / head ** 0.85))
    y0, z0 = pts[-1]
    pts.append((40.0, z0 - 0.15 * (40.0 - y0)))
    pts += [(42.0, 27.3), (44.0, 25.5), (60.0, 25.5), (61.2, 27.5), (63.0, 27.5)]
    return [(round(y, 3), round(z, 3)) for y, z in pts]


def _floor_at(y: float, prof) -> float:
    ys, zs = zip(*prof, strict=True)
    return float(np.interp(y, ys, zs))


def spillway(cfg: dict) -> list[dict]:
    prof = spillway_profile()
    fr = P.frame((SPILL_E, 0.0, 0.0))
    ground = lambda y: float(natural(np.array(SPILL_E), np.array(y), {}))  # noqa: E731
    slab = [(y, z) for y, z in prof] + [(y, z - 1.2) for y, z in reversed(prof)]
    out = [P.extrude("spillway_floor", slab, -SPILL_HALF - WALL, SPILL_HALF + WALL, "concrete",
                     frame=fr, group="spillway")]
    # training walls: crest level through the embankment, then 4.5 m above the floor (and never
    # below the surrounding ground, which they retain)
    ys = sorted({y for y, _ in prof} | set(np.arange(-48.0, 63.5, 2.0)))

    def top(y):
        if y <= 8.0:
            return CREST + 1.0
        low = max(_floor_at(y, prof) + 4.5, ground(y) + 0.6)
        return CREST + 1.0 + (low - CREST - 1.0) * min(1.0, (y - 8.0) / 8.0)

    wall = [(y, top(y)) for y in ys] + [(y, _floor_at(y, prof) - 1.2) for y in reversed(ys)]
    for side, (x0, x1) in (("w", (-SPILL_HALF - WALL, -SPILL_HALF)),
                           ("e", (SPILL_HALF, SPILL_HALF + WALL))):
        out.append(P.extrude(f"spillway_wall_{side}", wall, x0, x1, "concrete", frame=fr,
                             group="spillway"))
    # crest bridge (carries the crest road) on the walls and one central pier
    out.append(P.box("spillway_deck", (-SPILL_HALF - WALL, -4.5, CREST - 0.6),
                     (SPILL_HALF + WALL, 7.0, CREST + 0.15), "concrete", frame=fr,
                     group="spillway_bridge"))
    nose = [(0.45 * math.cos(a), -6.0 + 0.45 * math.sin(a))
            for a in np.linspace(math.pi, 2 * math.pi, 9)]
    pier = nose + [(0.45, 8.0), (-0.45, 8.0)]
    out.append(P.prism("spillway_pier", pier, 30.0, CREST - 0.6, "concrete", frame=fr,
                       group="spillway_bridge"))
    for side, y in (("u", -4.35), ("d", 6.85)):
        out.append(P.box(f"spillway_rail_{side}", (-SPILL_HALF - WALL, y - 0.06, CREST + 0.85),
                         (SPILL_HALF + WALL, y + 0.06, CREST + 1.0), "steel", frame=fr,
                         group="spillway_bridge"))
    posts = [(SPILL_E + x, y, CREST + 0.15, 0, 0, 0, 1)
             for x in np.arange(-SPILL_HALF, SPILL_HALF + 0.1, 2.0) for y in (-4.35, 6.85)]
    out.append(P.instances("spillway_posts", P.box("post", (-0.05, -0.05, 0), (0.05, 0.05, 0.85),
                                                   "steel"), posts, group="spillway_bridge"))
    return out


# ----------------------------------------------------------------------------- outlet works
def intake(cfg: dict, ground_up) -> list[dict]:
    te, tn = TOWER
    fr = P.frame((te, tn, 0.0))
    top = CREST + 3.0
    out = [P.box("intake_tower", (-4, -4, 1.0), (4, 4, top), "concrete", frame=fr, group="intake"),
           P.box("intake_house", (-3.6, -3.6, top), (3.6, 3.6, top + 3.2), "concrete",
                 frame=fr, group="intake"),
           P.box("intake_roof", (-4.3, -4.3, top + 3.2), (4.3, 4.3, top + 3.6), "roof",
                 frame=fr, group="intake")]
    for side, x in (("w", -4.05), ("e", 4.05)):
        out.append(P.box(f"intake_rack_{side}", (x - 0.06, -2.4, 3.0), (x + 0.06, 2.4, 13.0),
                         "dark_steel", frame=fr, group="intake"))
    for k, x in enumerate((-2.2, 0.0, 2.2)):
        out.append(P.box(f"intake_window_{k}", (x - 0.6, -3.66, top + 1.2), (x + 0.6, -3.58, top + 2.4),
                         "glass", frame=fr, group="intake"))
    # access bridge from the tower top to the upstream crest edge, on piers
    y0, y1 = 4.0, (-HW) - tn
    z0, z1 = top - 0.2, CREST + 0.15
    deck = [(y0, z0 - 0.8), (y1, z1 - 0.8), (y1, z1), (y0, z0)]
    out.append(P.extrude("intake_bridge", deck, -1.75, 1.75, "concrete", frame=fr,
                         group="intake_bridge"))
    deck_z = lambda y: z0 + (z1 - z0) * (y - y0) / (y1 - y0)  # noqa: E731
    for k, y in enumerate(np.arange(y0 + 28.0, y1 - 8.0, 28.0)):
        foot = float(ground_up(te, tn + y)) - 1.0
        out.append(P.box(f"intake_pier_{k}", (-1.2, y - 0.6, foot), (1.2, y + 0.6, deck_z(y) - 0.8),
                         "concrete", frame=fr, group="intake_bridge"))
    rail = [(y0, z0 + 0.95), (y1, z1 + 0.95), (y1, z1 + 1.05), (y0, z0 + 1.05)]
    for side, x in (("w", -1.7), ("e", 1.7)):
        out.append(P.extrude(f"intake_rail_{side}", rail, x - 0.05, x + 0.05, "steel", frame=fr,
                             group="intake_bridge"))
    posts = [(te + x, tn + y, deck_z(y), 0, 0, 0, 1)
             for y in np.arange(y0 + 1.0, y1, 2.5) for x in (-1.7, 1.7)]
    out.append(P.instances("intake_posts", P.box("post", (-0.04, -0.04, 0), (0.04, 0.04, 1.0),
                                                 "steel"), posts, group="intake_bridge"))
    # valve house at the downstream toe
    ve, vn = VALVE_HOUSE
    g = float(ground_up(ve, vn))
    fv = P.frame((ve, vn, 0.0))
    out += [P.box("valve_house", (-5, -3.5, g - 0.5), (5, 3.5, g + 4.6), "concrete", frame=fv,
                  group="valve_house"),
            P.box("valve_roof", (-5.4, -3.9, g + 4.6), (5.4, 3.9, g + 5.0), "roof", frame=fv,
                  group="valve_house"),
            P.box("valve_door", (-1.2, 3.46, g), (1.2, 3.56, g + 2.6), "dark_steel", frame=fv,
                  group="valve_house"),
            P.box("valve_apron", (-7, -5, g - 0.3), (7, 9, g + 0.06), "concrete", frame=fv,
                  group="valve_house")]
    return out


def seepage_weirs(cfg: dict, ground_up) -> list[dict]:
    """V-notch weir boxes at the toe drain outlets (hosts of SW-01 and SW-02)."""
    out = []
    for code in ("SW-01", "SW-02"):
        loc = layout.SENSOR_LOCATIONS[code]
        se, sn = loc.station - HALF, loc.offset
        ce, cn = se + 1.3, sn
        g = float(ground_up(ce, cn))
        fr = P.frame((ce, cn, 0.0))
        k = code[-1]
        out += [P.box(f"weir{k}_floor", (-1.2, -3.5, g - 0.9), (1.2, 3.5, g - 0.6), "concrete",
                      frame=fr, group="seepage_weir"),
                P.box(f"weir{k}_wall_w", (-1.2, -3.5, g - 0.9), (-0.95, 3.5, g + 0.25), "concrete",
                      frame=fr, group="seepage_weir"),
                P.box(f"weir{k}_wall_e", (0.95, -3.5, g - 0.9), (1.2, 3.5, g + 0.25), "concrete",
                      frame=fr, group="seepage_weir"),
                P.extrude(f"weir{k}_plate", [(1.0, g - 0.6), (1.06, g - 0.6), (1.06, g + 0.2),
                                             (1.0, g + 0.2)], -0.95, 0.95, "dark_steel",
                          frame=fr, group="seepage_weir"),
                P.box(f"weir{k}_kiosk", (1.35, -0.5, g - 0.2), (2.05, 0.5, g + 1.3), "kiosk",
                      frame=fr, group="seepage_weir")]
    return out


# ----------------------------------------------------------------------------- site (terrain-side)
def river_line(kind: str) -> list[tuple[float, float]]:
    if kind == "downstream":
        ns = np.arange(135.0, 604.0, 8.0)
        es = 6 + 18 * np.sin(2 * math.pi * (ns - 135) / 260) * smoothstep(135, 220, ns)
    else:
        ns = np.arange(-150.0, -804.0, -8.0)
        es = 25 * np.sin(2 * math.pi * (ns + 150) / 320) * smoothstep(-150, -260, ns)
    return [(round(float(e), 2), round(float(n), 2)) for e, n in zip(es, ns, strict=True)]


def protected_polygons() -> list[list[tuple[float, float]]]:
    sts = _stations(0, layout.CREST_LENGTH, 10.0)
    us = [(st - HALF, -(HW + US * (CREST - base_up(st))) - 8) for st in sts]
    ds = [(st - HALF, HW + DS * (CREST - base_up(st)) + 8) for st in sts]
    footprint = [(-HALF - 12, 0.0)] + us + [(HALF + 12, 0.0)] + ds[::-1]
    te, tn = TOWER
    return [footprint,
            [(SPILL_E - 22, -60), (SPILL_E + 22, -60), (SPILL_E + 22, 75), (SPILL_E - 22, 75)],
            [(te - 14, tn - 14), (te + 14, tn - 14), (te + 14, 0), (te - 14, 0)],
            [(-80, 95), (75, 95), (75, 140), (-80, 140)]]


def build(cfg: dict) -> Site:
    tpl = DamTemplate()
    comps = cfg.get("components", {})
    nat = lambda e, n: natural(np.asarray(e, float), np.asarray(n, float),  # noqa: E731
                               cfg.get("terrain", {}))
    gu = np.vectorize(bim.ground_up)
    prims = (embankment(comps.get("embankment", {})) + crest_furniture(comps.get("crest", {}))
             + spillway(comps.get("spillway", {})) + intake(comps.get("intake", {}), gu)
             + seepage_weirs(comps.get("weirs", {}), gu))
    prof = spillway_profile()
    spill_bed = [(SPILL_E, y) for y, _ in prof]
    channels = [
        {"id": "spillway_cut", "line": spill_bed, "bed": [z - 1.5 for _, z in prof],
         "half_width": SPILL_HALF + WALL, "bank": 7.0, "kind": "cut"},
        {"id": "spillway_discharge", "kind": "channel",
         "line": [(SPILL_E, 62.0), (176, 112), (150, 172), (110, 232), (70, 290), (20, 326),
                  (-14, 340)],
         "bed": [26.5, 21.5, 13.5, 6.0, 1.0, -1.2, -1.6], "half_width": 8.0, "bank": 10.0},
        {"id": "river", "kind": "channel", "line": river_line("downstream"),
         "bed": [-1.4 - 0.004 * (n - 135) for _, n in river_line("downstream")],
         "half_width": 5.0, "bank": 7.0},
        {"id": "old_river", "kind": "channel", "line": river_line("upstream"),
         "bed": [-1.2 + 0.004 * -n for _, n in river_line("upstream")],
         "half_width": 8.0, "bank": 10.0},
    ]
    roads = [
        {"id": "road_east", "line": [(213, 0), (250, 22), (300, 44), (380, 52), (470, 28), (599, 12)],
         "half_width": 3.2, "shoulder": 5.0, "start_level": CREST},
        {"id": "road_west", "line": [(-213, 0), (-252, -28), (-320, -58), (-420, -72), (-599, -96)],
         "half_width": 3.2, "shoulder": 5.0, "start_level": CREST},
        {"id": "road_valley", "line": [(40, 136), (72, 214), (94, 330), (80, 452), (104, 599)],
         "half_width": 3.0, "shoulder": 4.0},
    ]
    sensors = [(s.position[0], s.position[1]) for s in tpl.sensor_definitions()]
    cut_w, cut_e = SPILL_E - SPILL_HALF - WALL, SPILL_E + SPILL_HALF + WALL
    reservoir = [(-599.5, -799.5), (599.5, -799.5), (599.5, -HW + 2), (cut_e, -HW + 2),
                 (cut_e, -9.2), (cut_w, -9.2), (cut_w, -HW + 2), (-599.5, -HW + 2)]
    return Site(
        natural=nat,
        protected=protected_polygons(),
        protected_points=[(e, n, 14.0) for e, n in sensors],
        channels=channels,
        roads=roads,
        primitives=prims,
        water=[{"id": "reservoir", "name": "Reservoir", "level_sensor": "RL-01",
                "datum_level": FOUNDATION_LEVEL, "polygon": reservoir, "bottom_up": -10.0,
                "color": "#2c5e6c", "opacity": 0.9}],
        static_water=[{"id": "river_water", "channel": "river", "depth_m": 0.35, "width_m": 7.0}],
        reservoir_region=[(-600, -800), (600, -800), (600, -HW - 1), (-600, -HW - 1)],
        levels={"full_supply": FSL, "min_operating": MOL, "crest": CREST},
        disturbed=[[(-80, 98), (72, 98), (72, 136), (-80, 136)],
                   [(SPILL_E - 15, 58), (SPILL_E + 15, 58), (SPILL_E + 15, 76), (SPILL_E - 15, 76)],
                   [(HALF - 2, -10), (HALF + 14, -10), (HALF + 14, 10), (HALF - 2, 10)],
                   [(-HALF - 14, -10), (-HALF + 2, -10), (-HALF + 2, 10), (-HALF - 14, 10)]],
        exclusion=protected_polygons(),
        surface_rows=riprap_rows(cfg.get("components", {}).get("riprap", {})),
    )


def riprap_rows(cfg: dict) -> list[list[float]]:
    """Riprap boulders on the upstream face around the drawdown band (half-buried)."""
    rng = np.random.default_rng(cfg.get("seed", 5))
    density = cfg.get("density_per_m2", 0.04)
    lo_u, hi_u = cfg.get("band_up", [MOL - 6, CREST - 1.5])
    rows = []
    tilt = math.atan(1 / US)
    for st in np.arange(4.0, layout.CREST_LENGTH - 4, 1.0):
        e = st - HALF
        if SPILL_E - SPILL_HALF - WALL - 1.5 < e < SPILL_E + SPILL_HALF + WALL + 1.5:
            continue
        if abs(e - TOWER[0]) < 3.0:                 # under the intake bridge
            continue
        b = base_up(st)
        u0, u1 = max(lo_u, b + 0.5), hi_u
        if u1 <= u0:
            continue
        slope_len = (u1 - u0) * math.sqrt(1 + US * US)
        for _ in range(rng.poisson(density * slope_len)):
            u = rng.uniform(u0, u1)
            s = rng.uniform(0.7, 1.5)
            n = -(HW + US * (CREST - u))
            rows.append([e + rng.uniform(-0.5, 0.5), n, u - 0.3 * s, tilt + rng.normal(0, 0.15),
                         rng.normal(0, 0.15), rng.uniform(0, 2 * math.pi), s])
    return rows
