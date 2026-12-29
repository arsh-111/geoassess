# SensorSense API v1 (generated - do not edit)

Generated from `src/sensorsense/contracts/` by `scripts/export_contract.py`. Errors are RFC 7807 `application/problem+json`.

| service | method | path | response | status | errors |
|---|---|---|---|---|---|
| catalog | GET | `/api/v1/asset-types` | list[AssetTypeInfo] | 200 | - |
| catalog | GET | `/api/v1/sensor-kinds` | list[SensorKindInfo] | 200 | 422 |
| catalog | GET | `/api/v1/auth/config` | AuthConfig | 200 | - |
| assets | GET | `/api/v1/assets` | AssetPage | 200 | 422 |
| assets | POST | `/api/v1/assets` | AssetDetail | 201 | 409, 422 |
| assets | GET | `/api/v1/assets/{asset_id}` | AssetDetail | 200 | 404, 422 |
| assets | PATCH | `/api/v1/assets/{asset_id}` | AssetDetail | 200 | 404, 422 |
| assets | DELETE | `/api/v1/assets/{asset_id}` | - | 204 | 404 |
| assets | GET | `/api/v1/assets/{asset_id}/model` | BimModel | 200 | 404 |
| assets | GET | `/api/v1/assets/{asset_id}/scene` | SceneManifest | 200 | 404 |
| sensors | GET | `/api/v1/assets/{asset_id}/sensors` | list[Sensor] | 200 | 404 |
| sensors | POST | `/api/v1/assets/{asset_id}/sensors` | Sensor | 201 | 404, 409, 422 |
| sensors | GET | `/api/v1/assets/{asset_id}/sensors/{code}` | Sensor | 200 | 404, 422 |
| sensors | PATCH | `/api/v1/assets/{asset_id}/sensors/{code}` | Sensor | 200 | 404, 409, 422 |
| sensors | DELETE | `/api/v1/assets/{asset_id}/sensors/{code}` | - | 204 | 404, 409 |
| sensors | GET | `/api/v1/assets/{asset_id}/sensors/{code}/readings` | Series | 200 | 404, 422 |
| sensors | POST | `/api/v1/assets/{asset_id}/sensors/{code}/readings` | IngestResult | 200 | 404, 422 |
| sensors | POST | `/api/v1/assets/{asset_id}/sensors/{code}/readings/raw` | IngestResult | 200 | 404, 422 |
| sensors | GET | `/api/v1/assets/{asset_id}/sensors/{code}/readings/manual` | list[ManualReading] | 200 | 404, 422 |
| sensors | POST | `/api/v1/assets/{asset_id}/sensors/{code}/readings/manual` | IngestResult | 200 | 404, 422 |
| sensors | POST | `/api/v1/assets/{asset_id}/sensors/{code}/readings/profile` | IngestResult | 200 | 404, 422 |
| sensors | GET | `/api/v1/assets/{asset_id}/sensors/{code}/profile` | InclinometerProfile | 200 | 404, 422 |
| sensors | GET | `/api/v1/assets/{asset_id}/sensors/{code}/calibrations` | list[Calibration] | 200 | 404 |
| sensors | POST | `/api/v1/assets/{asset_id}/sensors/{code}/calibrations` | Calibration | 201 | 404, 409, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/status` | AssetStatus | 200 | 404 |
| analytics | GET | `/api/v1/assets/{asset_id}/timeline` | Timeline | 200 | 404 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/health` | Health | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/quality` | QualityReport | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/rca` | RootCause | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/lag` | LagResult | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/changepoints` | Changepoints | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/hysteresis` | HysteresisResult | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/forecast` | Forecast | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/synthesis` | AnalysisSynthesis | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/alerts` | AlertTimeline | 200 | 404, 422 |
| analytics | POST | `/api/v1/assets/{asset_id}/alerts/{alert_id}/ack` | AlertEpisode | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/behaviour` | BehaviourAssessment | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/envelope` | DesignEnvelope | 200 | 404 |
| analytics | PUT | `/api/v1/assets/{asset_id}/sensors/{code}/envelope` | DesignEnvelope | 200 | 404, 422 |
| analytics | DELETE | `/api/v1/assets/{asset_id}/sensors/{code}/envelope` | - | 204 | 404 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/tarp` | TarpPlan | 200 | 404 |
| analytics | PUT | `/api/v1/assets/{asset_id}/sensors/{code}/tarp` | TarpPlan | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/tarp/status` | TarpStatus | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/sensors/{code}/tof` | TimeOfFailure | 200 | 404, 422 |
| field | GET | `/api/v1/assets/{asset_id}/sensors/{code}/reading-flags` | list[ReadingFlag] | 200 | 404 |
| field | POST | `/api/v1/assets/{asset_id}/sensors/{code}/reading-flags` | ReadingFlagResult | 200 | 404, 422 |
| field | POST | `/api/v1/assets/{asset_id}/sensors/{code}/reading-flags/clear` | ReadingFlagResult | 200 | 404, 422 |
| field | GET | `/api/v1/assets/{asset_id}/inspections` | list[Inspection] | 200 | 404 |
| field | POST | `/api/v1/assets/{asset_id}/inspections` | Inspection | 201 | 404, 422 |
| field | POST | `/api/v1/assets/{asset_id}/inspections/{inspection_id}/photos` | InspectionPhoto | 201 | 404, 413, 415, 422 |
| field | GET | `/api/v1/assets/{asset_id}/inspections/{inspection_id}/photos/{photo_id}` | - | 200 | 404 |
| reports | GET | `/api/v1/assets/{asset_id}/report/narrative` | ReportNarrative | 200 | 404, 422 |
| reports | GET | `/api/v1/assets/{asset_id}/report/pdf` | - | 200 | 404, 422 |
| reports | GET | `/api/v1/assets/{asset_id}/report-schedules` | list[ReportSchedule] | 200 | 404 |
| reports | POST | `/api/v1/assets/{asset_id}/report-schedules` | ReportSchedule | 201 | 404, 422 |
| reports | DELETE | `/api/v1/assets/{asset_id}/report-schedules/{schedule_id}` | - | 204 | 404 |
| reports | GET | `/api/v1/assets/{asset_id}/reports` | list[GeneratedReport] | 200 | 404 |
| reports | GET | `/api/v1/assets/{asset_id}/reports/{report_id}/pdf` | - | 200 | 404 |
| analytics | GET | `/api/v1/assets/{asset_id}/escalations` | list[Escalation] | 200 | 404, 422 |
| analytics | POST | `/api/v1/assets/{asset_id}/escalations/{escalation_id}` | Escalation | 200 | 404, 409, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/audit` | AuditPage | 200 | 404, 422 |
| analytics | GET | `/api/v1/assets/{asset_id}/field-report` | FieldReport | 200 | 404 |
| analytics | GET | `/api/v1/assets/{asset_id}/zones` | ZoneSummary | 200 | 404 |
| analytics | POST | `/api/v1/assets/{asset_id}/sensors/{code}/what-if` | WhatIfResult | 200 | 404, 422 |
| assets | GET | `/api/v1/assets/{asset_id}/insar` | InsarLayer | 200 | 404 |
| assets | GET | `/api/v1/assets/{asset_id}/insar/{pid}` | InsarPointDetail | 200 | 404 |
| assets | DELETE | `/api/v1/assets/{asset_id}/insar` | - | 204 | 404 |
| analytics | GET | `/api/v1/assets/{asset_id}/models` | ModelStoreSummary | 200 | 404 |
| analytics | POST | `/api/v1/assets/{asset_id}/models/retrain` | RetrainResult | 202 | 404, 422 |
| assets | GET | `/api/v1/model-library` | list[LibraryModel] | 200 | 422 |
| assets | POST | `/api/v1/assets/{asset_id}/external-models` | ExternalModel | 201 | 404, 409, 422 |
| assets | DELETE | `/api/v1/assets/{asset_id}/external-models/{model_id}` | - | 204 | 404 |
| agent | POST | `/api/v1/assets/{asset_id}/ask` | AskResponse | 200 | 404, 422 |
| agent | POST | `/api/v1/assets/{asset_id}/ask/stream` | - | 200 | 404, 422 |
| agent | POST | `/api/v1/research` | ResearchResponse | 200 | 422 |
