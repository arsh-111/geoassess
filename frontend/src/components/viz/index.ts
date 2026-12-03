// Reusable, presentational visualisation components (see the viz-components skill).
// Data in via props (shapes from the generated contract types), no fetching inside.
import './viz.css';

export * from './core';
export * from './utils';
export { ForestPlot, type ForestRow, type ForestPlotProps } from './ForestPlot';
export { Correlogram, type CorrelogramProps } from './Correlogram';
export { HysteresisLoop, type HysteresisLoopProps } from './HysteresisLoop';
export {
  ConsensusChip,
  ConsistencyPanel,
  IndexTable,
  type CheckItem,
  type Confidence,
  type IndexTableProps,
} from './Consensus';
export { FanChart, type FanChartProps, type FanPoint } from './FanChart';
export { PitHistogram, ReliabilityDiagram } from './Calibration';
export { ControlChart, type ControlChartProps } from './ControlChart';
export { ContributionBars, type Contribution } from './ContributionBars';
export { EmbeddingScatter, type ScatterPoint } from './EmbeddingScatter';
export { ClusterSwimlane, type SwimlaneTrack, type SwimlaneTransition } from './ClusterSwimlane';
export { AlertTimeline, type TimelineEpisode, type TimelineEvent } from './AlertTimeline';
export {
  TimeSeriesChart,
  type TimeSeriesChartProps,
  type TsAlert,
  type TsBand,
  type TsEvent,
  type TsMarker,
  type TsSeries,
  CHANGE_LABEL,
} from './TimeSeriesChart';
export * from './timeseries';
export { DepartureHeatmap, type DepartureHeatmapProps } from './DepartureHeatmap';
export { departureColor, windowIndexAt } from './departure';
export { ChangeRow, FindingCard, type FindingCardProps } from './FindingCard';
export { TrackRecordCard } from './TrackRecordCard';
export { BASIS_LABEL, longDate, VERDICT_LABEL, verdictText } from './findingText';
export { InclinometerProfile, type InclinometerProfileProps } from './InclinometerProfile';
export * from './profile';
export { TarpTimeline, type TarpTimelineProps, type TarpTimelineEscalation } from './TarpTimeline';
export * from './tarp';
