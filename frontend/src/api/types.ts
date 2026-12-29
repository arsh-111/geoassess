// Convenience aliases over the generated contract types. Never hand-write response shapes.
import type { components, paths } from './schema';

type S = components['schemas'];

export type AssetType = S['AssetSummary']['type'];
export type Status = S['AssetSummary']['overall_status'];
export type Driver = S['AssetTypeInfo']['drivers'][number];
export type AssetSummary = S['AssetSummary'];
export type AssetDetail = S['AssetDetail'];
export type AssetPage = S['AssetPage'];
export type AssetCreate = S['AssetCreate'];
export type AssetUpdate = S['AssetUpdate'];
export type AssetTypeInfo = S['AssetTypeInfo'];
export type SensorKindInfo = S['SensorKindInfo'];
export type BimModel = S['BimModel'];
export type SceneManifest = S['SceneManifest'];
export type GeometryProvenance = SceneManifest['provenance'];
export type BimElement = S['BimElement'];
export type Sensor = S['Sensor'];
export type SensorCreate = S['SensorCreate'];
export type SensorUpdate = S['SensorUpdate'];
export type LocalPosition = S['LocalPosition'];
export type Series = S['Series'];
export type AssetStatus = S['AssetStatus'];
export type Timeline = S['Timeline'];
export type Health = S['Health'];
export type QualityReport = S['QualityReport'];
export type RootCause = S['RootCause'];
export type LagResult = S['LagResult'];
export type Changepoints = S['Changepoints'];
export type HysteresisResult = S['HysteresisResult'];
export type Forecast = S['Forecast'];
export type AskRequest = S['AskRequest'];
export type AskResponse = S['AskResponse'];
export type Problem = S['Problem'];
export type StatusCounts = S['StatusCounts'];
// round 2 (v0.4)
export type LagMethod = S['LagMethod'];
export type Correlogram = S['Correlogram'];
export type HysteresisConsensus = S['HysteresisConsensus'];
export type HysteresisLoopData = S['HysteresisLoop'];
export type ForecastPoint = S['ForecastPoint'];
export type ForecastMember = S['ForecastMember'];
export type ForecastEvaluation = S['ForecastEvaluation'];
export type ConsistencyCheck = S['ConsistencyCheck'];
export type AnalysisSynthesis = S['AnalysisSynthesis'];
export type AlertEpisode = S['AlertEpisode'];
export type AlertSource = S['AlertEpisode']['source'];
export type EventMarker = S['EventMarker'];
export type AlertTimeline = S['AlertTimeline'];
export type AlertAck = S['AlertAck'];
export type MspcChart = S['MspcChart'];
export type EmbeddingPoint = S['EmbeddingPoint'];
export type ClusterInfo = S['ClusterInfo'];
export type SensorTrack = S['SensorTrack'];
export type ClusterTransition = S['ClusterTransition'];
export type EarlyWarning = S['EarlyWarning'];
export type SensorCorrection = S['SensorCorrection'];
export type ModelHealth = S['ModelHealth'];
export type BehaviourAssessment = S['BehaviourAssessment'];
export type LibraryModel = S['LibraryModel'];
export type ExternalModel = S['ExternalModel'];
export type ExternalModelCreate = S['ExternalModelCreate'];
// round 4: plain-language behaviour findings
export type BehaviourSummary = S['BehaviourSummary'];
export type BehaviourFinding = S['BehaviourFinding'];
export type FeatureChange = S['FeatureChange'];
export type DepartureMatrix = S['DepartureMatrix'];
export type TrackRecord = S['TrackRecord'];
export type Verdict = NonNullable<S['AlertAck']['verdict']>;
// model store
export type ModelArtifact = S['ModelArtifact'];
export type ModelKind = S['ModelArtifact']['kind'];
export type ModelArtifactStatus = S['ModelArtifact']['status'];
export type ModelStoreSummary = S['ModelStoreSummary'];
export type RetrainRequest = S['RetrainRequest'];
export type RetrainResult = S['RetrainResult'];
// v0.6 reduction layer
export type ReadingLayer = NonNullable<S['Series']['layer']>;
export type Provenance = S['Provenance'];
export type InclinometerProfile = S['InclinometerProfile'];
export type ReducedSurvey = S['ReducedSurvey'];
export type ShearZone = S['ShearZone'];
export type Calibration = S['Calibration'];
export type CalibrationCreate = S['CalibrationCreate'];
export type ManualReading = S['ManualReading'];
export type IngestResult = S['IngestResult'];
export type SensorDataType = NonNullable<S['Sensor']['data_type']>;
// v0.6 Phase 2: design envelopes, TARP, escalations, audit
export type EnvelopePoint = S['EnvelopePoint'];
export type DesignEnvelope = S['DesignEnvelope'];
export type DesignEnvelopeCreate = S['DesignEnvelopeCreate'];
export type TarpTrigger = S['TarpTrigger'];
export type TarpLevelDef = S['TarpLevelDef'];
export type TarpPlan = S['TarpPlan'];
export type TarpPlanCreate = S['TarpPlanCreate'];
export type TarpCrossing = S['TarpCrossing'];
export type TarpStatus = S['TarpStatus'];
export type TimeOfFailure = S['TimeOfFailure'];
export type TofWindow = S['TofWindow'];
export type EnvelopePosition = S['TarpStatus']['envelope'];
export type EscalationAction = S['EscalationAction'];
export type Escalation = S['Escalation'];
export type EscalationState = S['Escalation']['status'];
export type EscalationUpdate = S['EscalationUpdate'];
export type AuditEvent = S['AuditEvent'];
export type AuditPage = S['AuditPage'];
export type { paths, components };

export const ASSET_TYPES: AssetType[] = [
  'dam',
  'tailings',
  'mine',
  'lake',
  'metro_station',
  'airport',
];
export const DRIVERS: Driver[] = [
  'rainfall',
  'water_level',
  'temperature',
  'excavation',
  'traffic',
  'barometric_pressure',
];
export const STATUS_ORDER: Record<Status, number> = { ALERT: 0, WATCH: 1, UNKNOWN: 2, OK: 3 };

// v0.7 digital twin: data origin, field verification, adaptive signal, zones, what-if
export type DataOrigin = NonNullable<S['AssetSummary']['data_origin']>;
export type FieldCause = NonNullable<S['AlertAck']['field_cause']>;
export type AdaptiveSignal = S['AdaptiveSignal'];
export type ZoneState = S['ZoneState'];
export type ZoneSummary = S['ZoneSummary'];
export type FieldReport = S['FieldReport'];
export type DriverAdjustment = S['DriverAdjustment'];
export type WhatIfRequest = S['WhatIfRequest'];
export type WhatIfResult = S['WhatIfResult'];

// v0.8: satellite InSAR layer
export type InsarLayer = S['InsarLayer'];
export type InsarPoint = S['InsarPoint'];
export type InsarPointDetail = S['InsarPointDetail'];
export type ReportNarrative = S['ReportNarrative'];
export type ReportSchedule = S['ReportSchedule'];
export type ReportScheduleCreate = S['ReportScheduleCreate'];
export type GeneratedReport = S['GeneratedReport'];
export type ReportKind = S['ReportNarrative']['kind'];
export type InspectionCreate = S['InspectionCreate'];
export type Inspection = S['Inspection'];
export type ReadingFlag = S['ReadingFlag'];
