"""The free model library manifest (code, reviewed like code).

Policy approved by the user: **open licences only** - CC0, CC BY, ODbL. Every entry records
where the file comes from, the licence *as quoted from the source page* (checked on
``verified_on``), the attribution to show, and how the served GLB is produced. Non-commercial,
share-alike-with-unclear-scope or unclear licences are never added (see ``EXCLUDED``).

``sha256`` / ``size_bytes`` pin the served file as produced by
``scripts/fetch_model_library.py`` on the date in ``verified_on``; the fetch script recomputes
them and writes ``data/external_models/library.lock.json`` (which ``registry`` prefers).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

ALLOWED_LICENCES = frozenset({"CC0-1.0", "CC-BY-4.0", "CC-BY-3.0", "ODbL-1.0"})

POLY_HAVEN_LICENCE_URL = "https://polyhaven.com/license"
POLY_HAVEN_QUOTE = ("Our assets are all licensed as CC0, which is effectively Public Domain. "
                    "[...] You can use our assets for any purpose, including commercial work. "
                    "[...] You do not need to give credit or attribution when using them.")

GNI_LICENCE_URL = "https://github.com/ZijianWang-ZW/GNI-BIM-Dataset"
GNI_QUOTE = ("All models are released with the authors' consent under the Creative Commons "
             "Attribution 4.0 International License (CC BY 4.0).")
GNI_ATTRIBUTION = ("GNI BIM Dataset, Wang, Fuchs, Wu, Esser, Wrabel, Borrmann - Technical "
                   "University of Munich, Georg Nemetschek Institute (2026), "
                   "doi:10.5281/zenodo.19722012, CC BY 4.0. Converted IFC -> GLB "
                   "(geometry only, recentred) by SensorSense.")
GNI_ZIP_URL = "https://zenodo.org/records/19722012/files/2026_BIMprojects.zip?download=1"
GNI_ZIP_MD5 = "bc4bfb90313162c68a3ec4e24a0d33cf"   # from the Zenodo record API


@dataclass(frozen=True)
class ManifestItem:
    library_id: str
    name: str
    description: str
    licence: str                       # SPDX id, must be in ALLOWED_LICENCES
    licence_url: str                   # page the licence was verified on
    licence_quote: str                 # quoted from that page
    attribution: str
    source_url: str                    # human-readable page of the original
    suggested_asset_types: tuple[str, ...]
    file_name: str                     # served file inside data/external_models/
    fetch: str                         # "polyhaven_gltf" | "zip_ifc"
    download_url: str                  # API / archive URL the fetch script reads
    member: str | None = None          # archive member (zip_ifc)
    archive_md5: str | None = None     # published checksum of the archive
    ifc_skip: tuple[str, ...] = ()     # extra IFC classes left out of the conversion
    format: str = "glb"
    sha256: str | None = None          # of the served file (pinned)
    size_bytes: int | None = None
    verified_on: str = "2026-11-24"
    notes: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)


def _polyhaven(asset_id: str, name: str, description: str, author: str,
               types: tuple[str, ...], **kw) -> ManifestItem:
    return ManifestItem(
        library_id=f"polyhaven-{asset_id.replace('_', '-')}", name=name,
        description=description, licence="CC0-1.0", licence_url=POLY_HAVEN_LICENCE_URL,
        licence_quote=POLY_HAVEN_QUOTE,
        attribution=f"{name} by {author}, Poly Haven (polyhaven.com), CC0 1.0. "
                    "glTF 1k packed to GLB by SensorSense.",
        source_url=f"https://polyhaven.com/a/{asset_id}", suggested_asset_types=types,
        file_name=f"polyhaven_{asset_id}_1k.glb", fetch="polyhaven_gltf",
        download_url=f"https://api.polyhaven.com/files/{asset_id}", **kw)


MANIFEST: list[ManifestItem] = [
    _polyhaven("concrete_road_barrier", "Concrete road barrier",
               "Jersey-type precast concrete barrier (~1.5 m long) for site perimeters, "
               "haul roads, airside works and street-level excavation hoarding.",
               "Amal Kumar", ("metro_station", "airport", "mine", "dam")),
    _polyhaven("street_lamp_01", "Street lamp",
               "Single-arm street lamp (~3.9 m) for station forecourts, aprons and access "
               "roads.", "Josh Dean", ("metro_station", "airport", "lake")),
    _polyhaven("flood_lights", "Flood light mast",
               "Twin flood light tower for night works in pits, on aprons and at dam "
               "construction sites.", "James Ray Cock", ("mine", "airport", "dam")),
    _polyhaven("portable_generator", "Portable generator",
               "Site generator (e.g. powering dewatering pumps or a remote logger hut).",
               "James Ray Cock", ("mine", "dam", "lake", "metro_station", "tailings")),
    _polyhaven("boulder_01", "Boulder",
               "Scanned boulder (~1.8 m) - rockfall debris on mine benches or riprap on "
               "lake shorelines and dam faces.", "Rico Cilliers", ("mine", "lake", "dam")),
]


def _gni(member: str, library_id: str, name: str, description: str,
         types: tuple[str, ...]) -> ManifestItem:
    return ManifestItem(
        library_id=library_id, name=name, description=description, licence="CC-BY-4.0",
        licence_url=GNI_LICENCE_URL, licence_quote=GNI_QUOTE,
        attribution=f"{name}: {member} from the {GNI_ATTRIBUTION}",
        source_url="https://doi.org/10.5281/zenodo.19722012", suggested_asset_types=types,
        file_name=f"gni_{member.removesuffix('.ifc')}.glb", fetch="zip_ifc",
        download_url=GNI_ZIP_URL, member=f"2026_BIMprojects/{member}",
        archive_md5=GNI_ZIP_MD5,
        # entourage / sanitary fittings: most of the triangles, none of the value here
        ifc_skip=("IFCBUILDINGELEMENTPROXY", "IFCFLOWTERMINAL"),
        notes="Student BIM coursework provided as is (no engineering warranty).")


MANIFEST += [
    _gni("model_0_arc.ifc", "gni-office-block", "Four-storey office block",
         "Architectural BIM of a 4-storey office building (~15 x 17 m, 20 m high): site "
         "office or control building, or the adjacent building monitored by tiltmeters.",
         ("dam", "mine", "metro_station", "lake")),
    _gni("model_3_arc.ifc", "gni-round-tower", "Round tower building",
         "Architectural BIM of a cylindrical multi-storey building (~16 m diameter, 20 m "
         "high) with an annex: tower-type operations or visitor building.",
         ("airport", "lake", "dam")),
    _gni("model_5_arc.ifc", "gni-low-rise-complex", "Low-rise building complex",
         "Architectural BIM of a low-rise building ensemble on a ~180 x 140 m site (up to "
         "18 m high): stand-in for a terminal or station entrance complex.",
         ("airport", "metro_station")),
]

# sha256 / size of the served GLB as produced by scripts/fetch_model_library.py on
# 2026-11-24 (Poly Haven 1k glTF packed; GNI IFC converted with web-ifc 0.0.77).
PINNED: dict[str, tuple[str, int]] = {
    "polyhaven-concrete-road-barrier":
        ("08b92b79c85fd7d1df315be3351bac7be5008257b307b077d8af26a28b619643", 3749748),
    "polyhaven-street-lamp-01":
        ("72e98a03b083a384d843d0126565a2b35bf7fc964fb9822222b83b8c3b50b2db", 2471576),
    "polyhaven-flood-lights":
        ("65a1c82241274893dc42a689770abecf4ee0ca4131a7f909ce682f3057322d39", 6837708),
    "polyhaven-portable-generator":
        ("7ffec8f85344a84c8f0b63498af70465f76ba72359baf18ce5b1ea16f8d5b199", 4185568),
    "polyhaven-boulder-01":
        ("794d886289c2e2ba4b6df0f2dff596ad1cb2a35fda8684a22a7b399f6b7a384e", 5770992),
    "gni-office-block":
        ("4c363a2fd07cfb60c3607ec242ee370ec745c9d0485662d22537b90df3b9d481", 3567872),
    "gni-round-tower":
        ("e7db73a798d9b4a314368ccd8839beeec3d77d8ad04ade48bdc41d9d2ffce268", 7193924),
    "gni-low-rise-complex":
        ("07eae74bb5a4433deafe35907b48a6708839c5cb0e9fec312cdfce4ce6678775", 10188516),
}
MANIFEST = [replace(m, sha256=PINNED[m.library_id][0], size_bytes=PINNED[m.library_id][1])
            if m.library_id in PINNED else m for m in MANIFEST]

# Candidates looked at and deliberately NOT added (policy: open licences only).
EXCLUDED: dict[str, str] = {
    "sketchfab.com (CC BY models)": "downloads require an account/API token; not fetchable "
                                    "unattended, and many models are CC BY-NC (excluded).",
    "NASA 3D Resources": "NASA media usage guidelines, not one of CC0 / CC BY / ODbL.",
    "Khronos glTF-Sample-Assets": "per-model licences; open ones are test objects of no use "
                                  "on an infrastructure asset.",
}


def by_id() -> dict[str, ManifestItem]:
    return {m.library_id: m for m in MANIFEST}
