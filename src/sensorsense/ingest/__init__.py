"""Ingestion adapters for real-world monitoring data (v0.7).

Each adapter parses a file the user already has (no network access here) into ``Channel``s,
and ``importer.import_asset`` turns them into an asset with instruments and readings through the
same services the API uses. Ingested assets are marked ``data_origin = "external"`` with a
``source_ref`` citation, so they are never confused with the synthetic benchmark assets.

- ``usgs``: USGS Water Services RDB (tab-separated) instantaneous- or daily-value files:
  reservoir / lake elevation, gage height, precipitation, air temperature, groundwater level.
- ``wide_csv``: one timestamp column + one column per channel (typical SHM / logger export:
  strain, displacement, acceleration RMS, tilt, temperature ...) with a JSON channel map.
- ``toa5``: Campbell Scientific TOA5 logger tables (same channel map).
- ``prisms``: automated total station prism exports -> displacement per prism.
- ``rest_json``: a monitoring platform's REST API (JSON) with a mapping config (vendor layouts
  must be confirmed with the vendor's API documentation; none is built in).
- ``egms``: Copernicus European Ground Motion Service (InSAR) point time series.

``formats.FORMATS`` is the registry; ``importer.import_asset`` creates a new asset,
``importer.add_channels`` adds instruments to an existing one.

CLI: ``python -m sensorsense.ingest --help``.
"""

from .channels import Channel, to_hourly

__all__ = ["Channel", "to_hourly"]
