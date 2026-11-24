import {
  CategoryScale,
  Chart,
  Filler,
  Legend,
  LinearScale,
  LineController,
  LineElement,
  PointElement,
  ScatterController,
  Tooltip,
  type ChartOptions,
} from 'chart.js';
import { cssVar } from '../viewer3d/colors';

Chart.register(
  LineController,
  ScatterController,
  LineElement,
  PointElement,
  LinearScale,
  CategoryScale,
  Filler,
  Tooltip,
  Legend,
);

export function chartColors() {
  return {
    observed: cssVar('--accent', '#1f6feb'),
    observedSoft: cssVar('--accent-soft', 'rgba(31,111,235,0.15)'),
    expected: cssVar('--series-expected', '#8a9099'),
    grid: cssVar('--border', '#d5d9de'),
    text: cssVar('--text-secondary', '#474c53'),
    critical: cssVar('--status-critical', '#d03b3b'),
  };
}

/** Shared options: no animation, crosshair-style index tooltips, one y-axis. */
export function baseOptions(yTitle: string, legend: boolean): ChartOptions<'line'> {
  const c = chartColors();
  return {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    normalized: true,
    interaction: { mode: 'index', intersect: false },
    plugins: {
      legend: { display: legend, labels: { color: c.text, boxWidth: 14 } },
      tooltip: { mode: 'index', intersect: false },
    },
    scales: {
      x: { ticks: { color: c.text, maxTicksLimit: 6, maxRotation: 0 }, grid: { color: c.grid } },
      y: {
        title: { display: Boolean(yTitle), text: yTitle, color: c.text },
        ticks: { color: c.text },
        grid: { color: c.grid },
      },
    },
    elements: { point: { radius: 0, hoverRadius: 3 }, line: { borderWidth: 2 } },
  };
}

export const shortDate = (iso: string) => iso.slice(0, 10);
