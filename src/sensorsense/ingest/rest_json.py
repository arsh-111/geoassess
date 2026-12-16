"""Pull readings from a monitoring platform's REST API (JSON) with a mapping config.

Wireless-sensor platforms (Senceive, Worldsensing CMT, Move Solutions, ...) expose readings over
HTTP, but their APIs are documented to customers only, so no vendor layout is built in: the
config says where the records are and how to read them. Confirm the paths with the vendor's API
documentation for your account.

    {
      "url": "https://example.invalid/api/v1/readings?from=2025-01-01",
      "headers": {"Authorization": "Bearer env:VENDOR_TOKEN"},   # env:NAME -> environment
      "records_path": "data.items",          # dotted path to the list of records
      "next_path": "links.next",             # optional: URL of the next page
      "max_pages": 50,
      "layout": "long",                      # long: one record per reading; wide: one per time
      "timestamp_field": "time",
      "id_field": "sensorId", "value_field": "value",          # long layout only
      "timezone": "UTC", "source": "Vendor API export",
      "channels": {"node-17/ch1": {"kind": "tiltmeter", "code": "TM-01", "scale": 1.0}}
    }

Secrets are never stored in the config: ``env:NAME`` is replaced by the environment variable
``NAME`` (an unset variable is an error). Only https URLs are accepted (http only for
localhost). Requests time out after 30 s; a non-2xx response is an error.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pandas as pd

from .channels import Channel
from .wide_csv import map_frame

TIMEOUT_S = 30.0
_ENV = re.compile(r"env:([A-Za-z_][A-Za-z0-9_]*)")


def _secret(value: str) -> str:
    def sub(m: re.Match) -> str:
        v = os.environ.get(m.group(1))
        if v is None:
            raise ValueError(f"environment variable {m.group(1)} is not set")
        return v
    return _ENV.sub(sub, str(value))


def _get(obj, path: str | None):
    if not path:
        return obj
    for key in path.split("."):
        if isinstance(obj, list) and key.isdigit():
            obj = obj[int(key)]
        elif isinstance(obj, dict):
            obj = obj.get(key)
        else:
            return None
    return obj


def _check_url(url: str) -> None:
    u = urlparse(url)
    if u.scheme == "https" or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1")):
        return
    raise ValueError(f"only https URLs are accepted (got {u.scheme or 'no scheme'}://)")


def fetch_records(cfg: dict, client: httpx.Client | None = None) -> list[dict]:
    """All records over the pages (``next_path``), at most ``max_pages`` requests."""
    url = cfg.get("url")
    if not url:
        raise ValueError("config needs 'url'")
    headers = {k: _secret(v) for k, v in (cfg.get("headers") or {}).items()}
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT_S, follow_redirects=False)
    records: list[dict] = []
    try:
        for _ in range(int(cfg.get("max_pages", 50))):
            _check_url(url)
            r = client.get(url, headers=headers)
            if r.status_code // 100 != 2:
                raise ValueError(f"GET {urlparse(url).path} returned HTTP {r.status_code}")
            body = r.json()
            page = _get(body, cfg.get("records_path"))
            if not isinstance(page, list):
                raise ValueError(f"records_path '{cfg.get('records_path')}' is not a list")
            records += page
            url = _get(body, cfg.get("next_path")) if cfg.get("next_path") else None
            if not url:
                break
        else:
            raise ValueError(f"more than max_pages={cfg.get('max_pages', 50)} pages")
    finally:
        if own:
            client.close()
    return records


def to_frame(records: list[dict], cfg: dict) -> pd.DataFrame:
    ts = cfg.get("timestamp_field", "timestamp")
    if cfg.get("layout", "long") == "wide":
        return pd.DataFrame([{**{k: _get(r, k) for k in cfg["channels"]},
                              ts: _get(r, ts)} for r in records])
    idf, vf = cfg.get("id_field", "id"), cfg.get("value_field", "value")
    long = pd.DataFrame({"t": [_get(r, ts) for r in records],
                         "id": [str(_get(r, idf)) for r in records],
                         "v": [_get(r, vf) for r in records]})
    if long.empty:
        raise ValueError("the API returned no records")
    wide = long.pivot_table(index="t", columns="id", values="v", aggfunc="last")
    return wide.reset_index().rename(columns={"t": ts})


def parse(path: Path, _map: dict | None = None, client: httpx.Client | None = None
          ) -> tuple[list[Channel], dict]:
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    frame = to_frame(fetch_records(cfg, client), cfg)
    host = urlparse(cfg["url"]).hostname
    channels, report = map_frame(frame, cfg, f"{host} API", ts_col=cfg.get("timestamp_field",
                                                                          "timestamp"))
    report["source"] = cfg.get("source") or f"REST API {host}"
    return channels, report
