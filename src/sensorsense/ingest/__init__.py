"""Ingestion adapters for real-world monitoring data (v0.7).

Each adapter parses a file the user already has (no network access here) into ``Channel``s,
and ``importer.import_asset`` turns them into an asset with instruments and readings through the
same services the API uses. Ingested assets are marked ``data_origin = "external"`` with a
``source_ref`` citation, so they are never confused with the synthetic benchmark assets.

- ``usgs``: USGS Water Services RDB (tab-separated) instantaneous- or daily-value files:
  reservoir / lake elevation, gage height, precipitation, air temperature, groundwater level.
- ``wide_csv``: one timestamp column + one column per channel (typical SHM / logger export:
  strain, displacement, acceleration RMS, tilt, temperature ...) with a JSON channel map.

CLI: ``python -m sensorsense.ingest --help``.
"""

from .channels import Channel, to_hourly

__all__ = ["Channel", "to_hourly"]
