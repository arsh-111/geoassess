"""Calibration history: which certificate applies at each timestamp, and known instrument
changes (certificate boundaries and probe-serial changes).

Certificates are dicts shaped like ``schemas.CalibrationCreate`` (or ``Calibration``, which adds
``id``/``sensor_code``). Validity is the half-open interval ``valid_from <= t < valid_to``.
An open-ended certificate (``valid_to`` None) is closed implicitly by the next certificate's
``valid_from``: adding a new certificate supersedes the open one, which is not an overlap.
An explicit ``valid_to`` that runs past the next ``valid_from`` is an overlap
(``find_overlaps``; the service answers 409).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

import numpy as np
import pandas as pd


def to_ts(value) -> pd.Timestamp:
    """tz-naive UTC timestamp (the analytics time base)."""
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return ts


def to_index(values) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(pd.to_datetime(list(values) if not isinstance(values, pd.Index)
                                          else values))
    if idx.tz is not None:
        idx = idx.tz_convert("UTC").tz_localize(None)
    return idx.astype("datetime64[ns]")


def sort_certificates(certs: Iterable[dict]) -> list[dict]:
    """Certificates ordered by ``valid_from`` (input is not modified)."""
    return sorted((dict(c) for c in certs), key=lambda c: to_ts(c["valid_from"]))


def effective_windows(certs: Sequence[dict]) -> list[tuple[pd.Timestamp, pd.Timestamp | None]]:
    """``(start, end)`` per certificate of a *sorted* list; end None = open-ended."""
    out = []
    for i, c in enumerate(certs):
        start = to_ts(c["valid_from"])
        end = to_ts(c["valid_to"]) if c.get("valid_to") is not None else None
        nxt = to_ts(certs[i + 1]["valid_from"]) if i + 1 < len(certs) else None
        if end is None or (nxt is not None and nxt < end):
            end = nxt if end is None else min(end, nxt)
        out.append((start, end))
    return out


def find_overlaps(certs: Iterable[dict], new: dict | None = None) -> list[tuple[int, int]]:
    """Pairs of positions (in sorted order, ``new`` included) whose explicit validity overlaps.
    Only an explicit ``valid_to`` beyond the next ``valid_from``, or two certificates starting at
    the same instant, count."""
    items = list(certs) + ([new] if new is not None else [])
    srt = sort_certificates(items)
    bad = []
    for i in range(len(srt) - 1):
        a, b = srt[i], srt[i + 1]
        a_from, b_from = to_ts(a["valid_from"]), to_ts(b["valid_from"])
        a_to = to_ts(a["valid_to"]) if a.get("valid_to") is not None else None
        if a_from == b_from or (a_to is not None and a_to > b_from):
            bad.append((i, i + 1))
    return bad


def certificate_index(certs: Sequence[dict], timestamps) -> np.ndarray:
    """Index into the *sorted* ``certs`` of the certificate valid at each timestamp, -1 where
    none is (before the first certificate, or after an explicit ``valid_to`` with no successor).
    """
    idx = to_index(timestamps)
    out = np.full(len(idx), -1, dtype=int)
    for i, (start, end) in enumerate(effective_windows(certs)):
        sel = idx >= start
        if end is not None:
            sel &= idx < end
        out[np.asarray(sel)] = i
    return out


def select_certificate(certs: Iterable[dict], timestamp) -> dict | None:
    srt = sort_certificates(certs)
    i = int(certificate_index(srt, [timestamp])[0])
    return srt[i] if i >= 0 else None


def known_changes(certs: Iterable[dict] = (), serials: Iterable[tuple] = ()) -> list[dict]:
    """Known instrument changes, oldest first.

    ``certs``: every certificate boundary after the first certificate is a change
    (``kind = "calibration"``). ``serials``: ``(timestamp, probe_serial)`` pairs in time order
    (survey or reading probe serials); each change of serial is a change (``kind = "probe"``).
    Each marker: ``{timestamp, kind, description, label, certificate, serial, previous}``."""
    out: list[dict] = []
    srt = sort_certificates(certs)
    for prev, cur in zip(srt, srt[1:], strict=False):
        name = cur.get("id") or cur.get("source") or cur.get("serial")
        old = prev.get("id") or prev.get("source") or prev.get("serial")
        out.append({"timestamp": to_ts(cur["valid_from"]), "kind": "calibration",
                    "description": f"new calibration certificate {name} (serial "
                                   f"{cur.get('serial')}) replaces {old}",
                    "certificate": name, "serial": cur.get("serial"),
                    "previous": prev.get("serial")})
    last = None
    for ts, serial in serials:
        if serial is None or (isinstance(serial, float) and np.isnan(serial)):
            continue
        if last is not None and serial != last:
            out.append({"timestamp": to_ts(ts), "kind": "probe",
                        "description": f"probe changed from {last} to {serial}",
                        "certificate": None, "serial": serial, "previous": last})
        last = serial
    # a probe swap usually comes with a new certificate at the same time: keep one marker per
    # instant, preferring the one that names the certificate, and mention both
    merged: dict[pd.Timestamp, dict] = {}
    for m in sorted(out, key=lambda m: (m["timestamp"], m["kind"] != "calibration")):
        if m["timestamp"] in merged:
            first = merged[m["timestamp"]]
            first["description"] += f"; {m['description']}"
            first["kind"] = "calibration+probe" if first["kind"] != m["kind"] else first["kind"]
        else:
            merged[m["timestamp"]] = dict(m)
    result = list(merged.values())
    for m in result:
        m["label"] = m["description"]          # short form used in service / evidence text
    return result


def change_near(changes: Sequence[dict], timestamp, tolerance: pd.Timedelta) -> dict | None:
    """The known change closest to ``timestamp`` within ``tolerance``, else None."""
    t = to_ts(timestamp)
    best = None
    for m in changes:
        d = abs(to_ts(m["timestamp"]) - t)
        if d <= tolerance and (best is None or d < best[0]):
            best = (d, m)
    return best[1] if best else None
