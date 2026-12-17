"""API contract: every endpoint, its service, method, path, parameters and models.

``build_contract_app()`` turns this table into a FastAPI app with stub handlers so that
``scripts/export_contract.py`` can publish contracts/openapi.json before (and independently
of) any implementation. ``tests/contract`` checks the real gateway against the same table.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any

from fastapi import Body, FastAPI, File, Query, UploadFile
from fastapi.responses import JSONResponse, Response

from . import schemas as s
from .catalog import DRIVERS

API_PREFIX = "/api/v1"


@dataclass(frozen=True)
class Endpoint:
    service: str                      # assets | sensors | analytics | agent | catalog
    method: str
    path: str                         # relative to API_PREFIX
    operation_id: str
    summary: str
    response: Any | None              # pydantic model / list[model]; None -> 204 No Content
    status_code: int = 200
    body: type | None = None
    query: dict[str, tuple[Any, Any]] = field(default_factory=dict)  # name -> (type, default)
    errors: tuple[int, ...] = (404, 422)
    media_type: str | None = None     # a non-JSON 200 body (e.g. application/pdf)
    upload: str | None = None         # multipart form field carrying one file


A, S = "/assets/{asset_id}", "/assets/{asset_id}/sensors/{code}"

ENDPOINTS: list[Endpoint] = [
    # ---------------------------------------------------------------- catalog
    Endpoint("catalog", "GET", "/asset-types", "list_asset_types",
             "Asset types the platform supports", list[s.AssetTypeInfo], errors=()),
    Endpoint("catalog", "GET", "/sensor-kinds", "list_sensor_kinds",
             "Instrument kinds, optionally those typical for one asset type",
             list[s.SensorKindInfo], query={"asset_type": (str | None, None)}, errors=(422,)),
    Endpoint("catalog", "GET", "/auth/config", "get_auth_config",
             "Sign-on settings for the browser (public; enabled=false when sign-on is off)",
             s.AuthConfig, errors=()),
    # ---------------------------------------------------------------- assets
    Endpoint("assets", "GET", "/assets", "list_assets", "List assets (tile view)",
             s.AssetPage, query={"type": (str | None, None), "q": (str | None, None)},
             errors=(422,)),
    Endpoint("assets", "POST", "/assets", "create_asset",
             "Create an asset, optionally with a synthetic demo history", s.AssetDetail,
             status_code=201, body=s.AssetCreate, errors=(409, 422)),
    Endpoint("assets", "GET", A, "get_asset", "Asset detail", s.AssetDetail),
    Endpoint("assets", "PATCH", A, "update_asset", "Rename / relocate / describe an asset",
             s.AssetDetail, body=s.AssetUpdate),
    Endpoint("assets", "DELETE", A, "delete_asset", "Delete an asset and all its data", None,
             status_code=204, errors=(404,)),
    Endpoint("assets", "GET", A + "/model", "get_asset_model", "BIM model for the 3D view",
             s.BimModel, errors=(404,)),
    Endpoint("assets", "GET", A + "/scene", "get_asset_scene",
             "Realistic 3D scene (3D Tiles layers, water, lighting, credits, provenance); "
             "404 when no scene has been built for the asset's type",
             s.SceneManifest, errors=(404,)),
    # ---------------------------------------------------------------- sensors + readings
    Endpoint("sensors", "GET", A + "/sensors", "list_sensors", "Instruments of an asset",
             list[s.Sensor], errors=(404,)),
    Endpoint("sensors", "POST", A + "/sensors", "create_sensor",
             "Add an instrument (simulated history or manual readings)", s.Sensor,
             status_code=201, body=s.SensorCreate, errors=(404, 409, 422)),
    Endpoint("sensors", "GET", S, "get_sensor", "One instrument", s.Sensor),
    Endpoint("sensors", "PATCH", S, "update_sensor", "Edit an instrument", s.Sensor,
             body=s.SensorUpdate, errors=(404, 409, 422)),
    Endpoint("sensors", "DELETE", S, "delete_sensor",
             "Delete an instrument and its readings (409 if it measures a driver other "
             "instruments depend on)", None, status_code=204, errors=(404, 409)),
    Endpoint("sensors", "GET", S + "/readings", "get_readings",
             "Readings, resampled. layer=raw returns stored values, layer=reduced the derived "
             "engineering values; both carry provenance and a gap mask",
             s.Series, query={"freq": (s.Freq, "D"), "start": (str | None, None),
                              "end": (str | None, None), "layer": (s.ReadingLayer, "reduced")}),
    Endpoint("sensors", "POST", S + "/readings", "ingest_readings",
             "Insert or update readings", s.IngestResult, body=s.ReadingBatch,
             errors=(404, 422)),
    Endpoint("sensors", "POST", S + "/readings/raw", "ingest_raw_readings",
             "Insert raw-unit readings (vibrating-wire frequency/digits + temperature)",
             s.IngestResult, body=s.RawUnitBatch, errors=(404, 422)),
    Endpoint("sensors", "GET", S + "/readings/manual", "list_manual_readings",
             "Hand-taken readings with reader, probe and notes (R-frontend-2)",
             list[s.ManualReading], query={"start": (str | None, None), "end": (str | None, None)},
             errors=(404, 422)),
    Endpoint("sensors", "POST", S + "/readings/manual", "ingest_manual_readings",
             "Insert hand-taken readings at irregular times (reader, probe, notes)",
             s.IngestResult, body=s.ManualBatch, errors=(404, 422)),
    Endpoint("sensors", "POST", S + "/readings/profile", "ingest_profile_readings",
             "Insert traversing-inclinometer surveys (depth x A0/A180/B0/B180)",
             s.IngestResult, body=s.ProfileBatch, errors=(404, 422)),
    Endpoint("sensors", "GET", S + "/profile", "get_profile",
             "Reduced inclinometer profile: corrected incremental and cumulative displacement "
             "against depth, resultant, azimuth and shear zone",
             s.InclinometerProfile, query={"start": (str | None, None), "end": (str | None, None),
                                           "max_surveys": (int, 12)}, errors=(404, 422)),
    Endpoint("sensors", "GET", S + "/calibrations", "list_calibrations",
             "Calibration certificates of an instrument, oldest first",
             list[s.Calibration], errors=(404,)),
    Endpoint("sensors", "POST", S + "/calibrations", "add_calibration",
             "Add a calibration certificate. Readings are reduced with the certificate valid "
             "at their time; a new certificate marks a known instrument change",
             s.Calibration, status_code=201, body=s.CalibrationCreate, errors=(404, 409, 422)),
    # ---------------------------------------------------------------- analytics
    Endpoint("analytics", "GET", A + "/status", "get_asset_status",
             "OK/WATCH/ALERT for every instrument", s.AssetStatus, errors=(404,)),
    Endpoint("analytics", "GET", A + "/timeline", "get_timeline",
             "Daily drivers and residuals for the time slider", s.Timeline, errors=(404,)),
    Endpoint("analytics", "GET", S + "/health", "get_health", "Instrument status and reasons",
             s.Health),
    Endpoint("analytics", "GET", S + "/quality", "get_quality", "Data-quality checks",
             s.QualityReport, query={"days": (int, 60)}),
    Endpoint("analytics", "GET", S + "/rca", "get_root_cause", "Root cause analysis",
             s.RootCause),
    Endpoint("analytics", "GET", S + "/lag", "get_lag", "Response lag behind a driver",
             s.LagResult, query={"driver": (str, "rainfall")}),
    Endpoint("analytics", "GET", S + "/changepoints", "get_changepoints",
             "PELT changepoints", s.Changepoints, query={"on": (str, "residual")}),
    Endpoint("analytics", "GET", S + "/hysteresis", "get_hysteresis",
             "Hysteresis loop metrics", s.HysteresisResult,
             query={"load": (str, "water_level"), "include_loop": (bool, False)}),
    Endpoint("analytics", "GET", S + "/forecast", "get_forecast",
             "Forecast with conformal intervals", s.Forecast,
             query={"horizon_hours": (int, 72)}),
    Endpoint("analytics", "GET", S + "/synthesis", "get_synthesis",
             "Cross-feature consensus of lag, hysteresis and forecast", s.AnalysisSynthesis),
    Endpoint("analytics", "GET", A + "/alerts", "get_alert_timeline",
             "Alert episodes over time (health, quality, behaviour, MSPC, self-check)",
             s.AlertTimeline, query={"since": (str | None, None), "until": (str | None, None)},
             errors=(404, 422)),
    Endpoint("analytics", "POST", A + "/alerts/{alert_id}/ack", "acknowledge_alert",
             "Acknowledge an alert episode (human in the loop)", s.AlertEpisode,
             body=s.AlertAck, errors=(404, 422)),
    Endpoint("analytics", "GET", A + "/behaviour", "get_behaviour",
             "Asset-wide behavioural assessment: MSPC (PCA T2/SPE), PCA + UMAP embeddings, "
             "clusters, transitions, early warnings, self-corrections and model health",
             s.BehaviourAssessment, query={"window_days": (int, 14)}, errors=(404, 422)),
    # ---------------------------------------------------------------- design / TARP (v0.6)
    Endpoint("analytics", "GET", S + "/envelope", "get_envelope",
             "Design-predicted envelope of an instrument (404 if none)",
             s.DesignEnvelope, errors=(404,)),
    Endpoint("analytics", "PUT", S + "/envelope", "put_envelope",
             "Import or replace the design envelope (audited)",
             s.DesignEnvelope, body=s.DesignEnvelopeCreate, errors=(404, 422)),
    Endpoint("analytics", "DELETE", S + "/envelope", "delete_envelope",
             "Remove the design envelope (audited)", None, status_code=204, errors=(404,)),
    Endpoint("analytics", "GET", S + "/tarp", "get_tarp_plan",
             "TARP levels of an instrument (404 if none)", s.TarpPlan, errors=(404,)),
    Endpoint("analytics", "PUT", S + "/tarp", "put_tarp_plan",
             "Define or replace the TARP levels (versioned, audited)",
             s.TarpPlan, body=s.TarpPlanCreate, errors=(404, 422)),
    Endpoint("analytics", "GET", S + "/tarp/status", "get_tarp_status",
             "Design signal: current TARP level, envelope position and crossing history "
             "(independent of the statistical health signal)",
             s.TarpStatus, query={"since": (str | None, None)}, errors=(404, 422)),
    Endpoint("analytics", "GET", S + "/tof", "get_time_of_failure",
             "Inverse-velocity time-of-failure prediction for several fit windows, with "
             "caveats (at = hindcast as of a past date)",
             s.TimeOfFailure, query={"at": (str | None, None)}, errors=(404, 422)),
    # ---------------------------------------------------------------- field workflow (v0.8)
    Endpoint("field", "GET", S + "/reading-flags", "list_reading_flags",
             "Readings marked invalid (raw readings unchanged; analytics leave them out)",
             list[s.ReadingFlag], errors=(404,)),
    Endpoint("field", "POST", S + "/reading-flags", "flag_readings",
             "Mark readings invalid (audited; analytics recompute without them)",
             s.ReadingFlagResult, body=s.ReadingFlagRequest),
    Endpoint("field", "POST", S + "/reading-flags/clear", "unflag_readings",
             "Remove invalid flags (audited)", s.ReadingFlagResult, body=s.ReadingFlagRequest),
    Endpoint("field", "GET", A + "/inspections", "list_inspections",
             "Field inspections of an asset, newest first", list[s.Inspection], errors=(404,)),
    Endpoint("field", "POST", A + "/inspections", "create_inspection",
             "Record a field inspection (audited)", s.Inspection, status_code=201,
             body=s.InspectionCreate),
    Endpoint("field", "POST", A + "/inspections/{inspection_id}/photos",
             "add_inspection_photo",
             "Attach a photo (JPEG, PNG or WebP; size-limited)", s.InspectionPhoto,
             status_code=201, errors=(404, 413, 415, 422), upload="file"),
    Endpoint("field", "GET", A + "/inspections/{inspection_id}/photos/{photo_id}",
             "get_inspection_photo", "An inspection photo", None, status_code=200,
             errors=(404,), media_type="image/*"),
    # ---------------------------------------------------------------- reports (v0.8)
    Endpoint("reports", "GET", A + "/report/narrative", "get_report_narrative",
             "Report narrative from the analyses; assistant=true lets the assistant rephrase it "
             "(kept only if no number changed)",
             s.ReportNarrative, query={"kind": (str, "status"), "assistant": (bool, False)}),
    Endpoint("reports", "GET", A + "/report/pdf", "get_report_pdf",
             "The report as a PDF, generated now", None, status_code=200,
             query={"kind": (str, "status"), "assistant": (bool, False)},
             media_type="application/pdf"),
    Endpoint("reports", "GET", A + "/report-schedules", "list_report_schedules",
             "Recurring reports of an asset", list[s.ReportSchedule], errors=(404,)),
    Endpoint("reports", "POST", A + "/report-schedules", "create_report_schedule",
             "Schedule a recurring report (audited)", s.ReportSchedule, status_code=201,
             body=s.ReportScheduleCreate),
    Endpoint("reports", "DELETE", A + "/report-schedules/{schedule_id}",
             "delete_report_schedule", "Stop a recurring report (audited)", None,
             status_code=204, errors=(404,)),
    Endpoint("reports", "GET", A + "/reports", "list_reports",
             "Reports generated by the schedules, newest first", list[s.GeneratedReport],
             errors=(404,)),
    Endpoint("reports", "GET", A + "/reports/{report_id}/pdf", "get_generated_report_pdf",
             "Download a generated report", None, status_code=200, errors=(404,),
             media_type="application/pdf"),
    Endpoint("analytics", "GET", A + "/escalations", "list_escalations",
             "Escalations created by TARP crossings",
             list[s.Escalation], query={"status": (str | None, None),
                                        "include_historical": (bool, True)}, errors=(404, 422)),
    Endpoint("analytics", "POST", A + "/escalations/{escalation_id}", "update_escalation",
             "Acknowledge, record an action, add a note or close an escalation (audited)",
             s.Escalation, body=s.EscalationUpdate, errors=(404, 409, 422)),
    Endpoint("analytics", "GET", A + "/audit", "list_audit_events",
             "Append-only audit log of the asset (newest first)",
             s.AuditPage, query={"limit": (int, 100), "offset": (int, 0),
                                 "entity_type": (str | None, None)}, errors=(404, 422)),
    # ---------------------------------------------------------------- digital twin (v0.7)
    Endpoint("analytics", "GET", A + "/field-report", "get_field_report",
             "Status and audit summary for export: both signals per instrument, open "
             "escalations and acknowledged / field-verified alerts", s.FieldReport,
             errors=(404,)),
    Endpoint("analytics", "GET", A + "/zones", "get_zone_summary",
             "Zone states for the 3D view: worst status, highest TARP level, largest residual "
             "departure and adaptive early-warning alarms per zone", s.ZoneSummary,
             errors=(404,)),
    Endpoint("analytics", "POST", S + "/what-if", "simulate_what_if",
             "What-if driver scenario: predicted response with conformal interval and TARP "
             "level per day", s.WhatIfResult, body=s.WhatIfRequest, errors=(404, 422)),
    # ---------------------------------------------------------------- InSAR layer (v0.8)
    Endpoint("assets", "GET", A + "/insar", "get_insar_layer",
             "Satellite InSAR points near the asset (EGMS import) with mean velocity",
             s.InsarLayer, errors=(404,)),
    Endpoint("assets", "GET", A + "/insar/{pid}", "get_insar_point",
             "One InSAR point: displacement series and the nearest instruments",
             s.InsarPointDetail, errors=(404,)),
    Endpoint("assets", "DELETE", A + "/insar", "delete_insar_layer",
             "Remove the asset's InSAR layer", None, status_code=204, errors=(404,)),
    # ---------------------------------------------------------------- model store
    Endpoint("analytics", "GET", A + "/models", "list_models",
             "Fitted models persisted for this asset (versions, freshness, metrics)",
             s.ModelStoreSummary, errors=(404,)),
    Endpoint("analytics", "POST", A + "/models/retrain", "retrain_models",
             "Queue a refit of this asset's models (runs in the background)",
             s.RetrainResult, status_code=202, body=s.RetrainRequest, errors=(404, 422)),
    # ---------------------------------------------------------------- model library
    Endpoint("assets", "GET", "/model-library", "list_model_library",
             "Freely licensed 3D models that can be placed on assets", list[s.LibraryModel],
             query={"asset_type": (str | None, None)}, errors=(422,)),
    Endpoint("assets", "POST", A + "/external-models", "add_external_model",
             "Place a library model on an asset", s.ExternalModel, status_code=201,
             body=s.ExternalModelCreate, errors=(404, 409, 422)),
    Endpoint("assets", "DELETE", A + "/external-models/{model_id}", "remove_external_model",
             "Remove a placed library model", None, status_code=204, errors=(404,)),
    # ---------------------------------------------------------------- agent
    Endpoint("agent", "POST", A + "/ask", "ask", "Ask the assistant about this asset",
             s.AskResponse, body=s.AskRequest, errors=(404, 422)),
    Endpoint("agent", "POST", A + "/ask/stream", "ask_stream",
             "Ask the assistant, streamed as server-sent events: tool_start / tool_end per "
             "tool call, then one answer event (an AskResponse) or an error event",
             None, status_code=200, body=s.AskRequest, errors=(404, 422),
             media_type="text/event-stream"),
    Endpoint("agent", "POST", "/research", "research", "Cited answer from the runbooks",
             s.ResearchResponse, body=s.AskRequest, errors=(422,)),
]

assert len({e.operation_id for e in ENDPOINTS}) == len(ENDPOINTS), "duplicate operationId"
DRIVER_QUERY_VALUES = DRIVERS  # accepted values of the ?driver= / ?load= parameters


def _stub(endpoint: Endpoint):
    """Build a handler whose signature declares the endpoint's params for OpenAPI."""
    params = [p.strip("{}") for p in endpoint.path.split("/") if p.startswith("{")]
    annotations: dict[str, Any] = {name: str for name in params}
    defaults: dict[str, Any] = {}
    for name, (typ, default) in endpoint.query.items():
        annotations[name] = typ
        defaults[name] = Query(default)
    if endpoint.body is not None:
        annotations["body"] = endpoint.body
        defaults["body"] = Body(...)
    if endpoint.upload:
        annotations[endpoint.upload] = UploadFile
        defaults[endpoint.upload] = File(...)

    def handler(**kwargs):  # pragma: no cover - contract stub, never executed
        raise NotImplementedError

    sig_params = [inspect.Parameter(n, inspect.Parameter.KEYWORD_ONLY, annotation=t,
                                    default=defaults.get(n, inspect.Parameter.empty))
                  for n, t in annotations.items()]
    handler.__signature__ = inspect.Signature(sig_params)
    handler.__name__ = endpoint.operation_id
    return handler


def build_contract_app() -> FastAPI:
    app = FastAPI(title="SensorSense API", version="1.0.0",
                  description="Contract for the SensorSense services (assets, sensors, "
                              "analytics, agent).")
    problem = {"model": s.Problem, "content": {"application/problem+json": {}}}
    for e in ENDPOINTS:
        app.add_api_route(
            API_PREFIX + e.path, _stub(e), methods=[e.method], operation_id=e.operation_id,
            summary=e.summary, tags=[e.service], status_code=e.status_code,
            response_model=e.response,
            response_class=Response if e.response is None else JSONResponse,
            responses=responses_of(e, problem))
    return app


def responses_of(e: Endpoint, problem: dict) -> dict:
    out: dict = {code: problem for code in e.errors}
    if e.media_type:
        out[e.status_code] = {"description": "File",
                              "content": {e.media_type: {"schema": {"type": "string",
                                                                    "format": "binary"}}}}
    return out
