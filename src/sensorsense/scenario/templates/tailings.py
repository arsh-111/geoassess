"""Tailings storage facility (v0.8): the embankment-dam scenario with the decant pond as the
shared ``water_level`` driver.

shortcut: reuses the dam's physics, instruments, incidents and BIM (a raised embankment
retaining a pond behaves like a water-retaining embankment for these instruments); add
tailings-specific beach / phreatic-surface / raise-sequence physics when a site needs them."""

from __future__ import annotations

from ...contracts.catalog import ASSET_TYPE_INFO
from .dam import DamTemplate

INFO = ASSET_TYPE_INFO["tailings"]


class TailingsTemplate(DamTemplate):
    asset_type = "tailings"
    label = INFO["label"]
    description = INFO["description"]
    default_name = "Ridge Tailings Facility"
