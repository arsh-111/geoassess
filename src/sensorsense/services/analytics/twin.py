"""Digital twin (v0.7): what-if scenarios, zone states and the field report."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pandas as pd

from ...analytics.criticality import zone_criticality
from ...contracts import schemas as s
from ...db import session_scope
from ..assets import service as assets
from ..audit import service as audit
from .alerts import _episodes, _with_acks
from .runtime import _code, _run, jsonable, load
from .service import _design_signal, status_by_code

_STATUS_RANK = {"OK": 0, "UNKNOWN": 1, "WATCH": 2, "ALERT": 3}


def what_if(asset_id: str, code: str, body: s.WhatIfRequest) -> s.WhatIfResult:
    """Predicted response of one instrument under adjusted drivers (analytics.whatif)."""
    from ...analytics import tarp, whatif
    from ..escalation import service as escalation

    ad = load(asset_id)
    c = _code(ad, code, response_only=True)
    plan = escalation.plan_of(asset_id, c)
    start = None
    if body.start is not None:
        start = pd.Timestamp(body.start)
        start = start.tz_convert("UTC").tz_localize(None) if start.tzinfo else start
    r = _run(whatif.simulate, ad, c, [a.model_dump() for a in body.adjustments], body.days,
             start, plan, tarp.evaluate_tarp)
    return s.WhatIfResult(**jsonable(r))


def zone_summary(asset_id: str) -> s.ZoneSummary:
    """Per zone: worst statistical status, highest TARP level, largest residual departure and
    the instruments with an adaptive early-warning alarm (response instruments only)."""
    rows = status_by_code(asset_id)
    ad = load(asset_id)
    groups: dict[str, list[str]] = {}
    for c in ad.list_codes(include_drivers=False):
        groups.setdefault(ad.spec(c).zone or "unzoned", []).append(c)
    zones = []
    for zone, codes in sorted(groups.items()):
        pos = np.array([ad.spec(c).position for c in codes], dtype=float)
        statuses = [rows.get(c, {}).get("status", "UNKNOWN") for c in codes]
        zs = [abs(z) for c in codes
              if (z := rows.get(c, {}).get("residual_z_30d")) is not None]
        design = [d for c in codes if (d := _design_signal(ad, c)) is not None
                  and d.rank is not None]
        top = max(design, key=lambda d: d.rank, default=None)
        worst = max(statuses, key=_STATUS_RANK.__getitem__)
        ew = [c for c in codes if rows.get(c, {}).get("early_warning")]
        # shortcut: top rank = number of levels - 1 (true for the default Green..Black ranks);
        # read the plan's ranks if custom rank gaps appear.
        crit = zone_criticality(worst, None if top is None else top.rank,
                                None if top is None else max(len(top.levels or []) - 1, 1),
                                max(zs) if zs else None, len(ew), len(codes))
        zones.append(s.ZoneState(
            zone=zone, sensor_codes=codes,
            centroid=s.LocalPosition(east=float(pos[:, 0].mean()),
                                     north=float(pos[:, 1].mean()), up=float(pos[:, 2].mean())),
            statistical_signal=worst,
            design_level=None if top is None else top.level,
            design_rank=None if top is None else top.rank,
            max_abs_z=round(max(zs), 2) if zs else None,
            early_warning=ew, criticality=crit["score"], criticality_band=crit["band"],
            criticality_parts=crit["parts"]))
    return s.ZoneSummary(asset_id=asset_id, zones=zones)


def field_report(asset_id: str) -> s.FieldReport:
    """Exportable status and audit summary (both signals, open escalations, verifications)."""
    from ..escalation import service as escalation

    rows = status_by_code(asset_id)
    ad = load(asset_id)
    with session_scope() as session:
        a = assets.get_or_404(session, asset_id)
        name, origin, ref = a.name, a.data_origin or "synthetic", a.source_ref or ""
    sensors_out = []
    for c in ad.list_codes():
        sp = ad.spec(c)
        d = _design_signal(ad, c) if sp.role != "driver" else None
        sensors_out.append(s.FieldReportSensor(
            code=c, zone=sp.zone, role=sp.role,
            statistical_signal=rows.get(c, {}).get("status", "UNKNOWN"),
            design_level=None if d is None else d.level,
            design_rank=None if d is None else d.rank,
            early_warning=bool(rows.get(c, {}).get("early_warning"))))
    open_esc = [e for e in escalation.list_escalations(asset_id) if e.status != "closed"]
    verifications, counts = [], {}
    for e in _with_acks(asset_id, _episodes(ad)):
        if not e.acknowledged:
            continue
        verifications.append(s.FieldVerification(
            alert_id=e.id, sensor_code=e.sensor_code, source=e.source, level=e.level,
            start=e.start, title=e.title, verdict=e.verdict, field_cause=e.field_cause,
            inspected_at=e.inspected_at, acknowledged_by=e.acknowledged_by,
            note=e.acknowledgement_note or ""))
        if e.field_cause:
            counts[e.field_cause] = counts.get(e.field_cause, 0) + 1
    return s.FieldReport(asset_id=asset_id, asset_name=name, generated_at=datetime.now(UTC),
                         data_origin=origin, source_ref=ref, sensors=sensors_out,
                         open_escalations=open_esc, verifications=verifications,
                         cause_counts=counts,
                         audit_events=audit.list_events(asset_id, limit=1).total)
