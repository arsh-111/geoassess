"""Scene configuration (``scene3d/configs/*.json``), validated before anything is generated."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Provenance = Literal["synthetic", "design", "surveyed"]


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Extent(_M):
    east: tuple[float, float]
    north: tuple[float, float]


class Detail(_M):
    seed: int = 1
    amplitude_m: float = 18.0
    wavelength_m: float = 320.0
    ridge_amplitude_m: float = 12.0
    ridge_wavelength_m: float = 180.0
    fade_inner_m: float = 20.0
    fade_outer_m: float = 150.0


class Ranges(_M):
    height_m: float = 40.0
    start_m: float = 280.0
    end_m: float = 590.0
    wavelength_m: float = 260.0


class Stratum(_M):
    id: str
    name: str
    depth_m: float | None              # thickness; None = to the base of the block
    material: str
    variation: float = 0.3


class Surface(_M):
    ground: list[str] = Field(min_length=1, max_length=3)
    rock: str
    drawdown: str
    submerged: str
    channel: str
    disturbed: str
    rock_slope_deg: tuple[float, float] = (28.0, 42.0)


class Tiles(_M):
    split: int = Field(4, ge=1, le=8)
    leaf_texture_px: int = 1024
    leaf_normal_px: int = 512
    root_step_m: float = 16.0
    root_texture_px: int = 1024


class Terrain(_M):
    step_m: float = Field(4.0, gt=0.5)
    base_up: float = -60.0
    valley: dict = Field(default_factory=dict)        # adapter-specific shaping
    detail: Detail = Detail()
    ranges: Ranges | None = None
    strata: list[Stratum] = Field(min_length=1)
    surface: Surface
    tiles: Tiles = Tiles()


class Material(_M):
    source: str | None = None          # sources.SOURCES id (texture set)
    scale_m: float = 3.0               # metres per texture repeat
    color: str | None = None           # base colour (multiplies the texture), #rrggbb
    roughness: float | None = None
    metallic: float = 0.0
    alpha: float = 1.0
    emissive: str | None = None


class Scatter(_M):
    id: str
    models: list[str] = Field(min_length=1)          # sources.SOURCES ids (kind model)
    layer: Literal["vegetation", "structure"] = "vegetation"
    placement: Literal["terrain", "adapter:riprap"] = "terrain"
    density_per_ha: float = 4.0
    scale: tuple[float, float] = (0.8, 1.2)
    slope_deg: tuple[float, float] = (0.0, 30.0)
    up_range: tuple[float, float] | None = None
    riparian: bool = False             # concentrate along channels
    embed_m: float = 0.1
    tilt_deg: float = 4.0
    target_triangles: int = 800        # per model after decimation
    model_size_m: float | None = None  # normalise each model's largest side to this
    seed: int = 1


class Lighting(_M):
    sun_azimuth_deg: float = 315.0     # clockwise from north
    sun_elevation_deg: float = 42.0
    hdri: str | None = None            # sources id used for image-based lighting


class Output(_M):
    compression: Literal["quantize", "draco", "none"] = "quantize"
    image_format: Literal["WEBP", "JPEG"] = "WEBP"
    image_quality: int = Field(82, ge=40, le=100)


class SceneConfig(_M):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,40}$")
    asset_type: str
    name: str
    provenance: Provenance = "synthetic"
    provenance_note: str
    extent: Extent
    terrain: Terrain
    materials: dict[str, Material]
    components: dict[str, Any] = Field(default_factory=dict)   # adapter-specific
    scatter: list[Scatter] = Field(default_factory=list)
    lighting: Lighting = Lighting()
    output: Output = Output()

    @model_validator(mode="after")
    def _materials_known(self) -> SceneConfig:
        from .sources import SOURCES

        used = {s.material for s in self.terrain.strata} | set(self.terrain.surface.ground) | {
            self.terrain.surface.rock, self.terrain.surface.drawdown,
            self.terrain.surface.submerged, self.terrain.surface.channel,
            self.terrain.surface.disturbed}
        missing = sorted(used - set(self.materials))
        if missing:
            raise ValueError(f"materials not defined: {', '.join(missing)}")
        for name, m in self.materials.items():
            if m.source and SOURCES.get(m.source, None) is None:
                raise ValueError(f"material {name}: unknown source {m.source}")
        for sc in self.scatter:
            bad = [m for m in sc.models if m not in SOURCES or SOURCES[m].kind != "model"]
            if bad:
                raise ValueError(f"scatter {sc.id}: not open-licence models: {bad}")
        if self.lighting.hdri and self.lighting.hdri not in SOURCES:
            raise ValueError(f"unknown HDRI source {self.lighting.hdri}")
        return self


def load(path: str | Path) -> SceneConfig:
    return SceneConfig.model_validate(json.loads(Path(path).read_text("utf-8")))
