import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { TimeSeriesChart } from './TimeSeriesChart';
import { clampView, DAY, decimate, outsideRuns, zoomAt } from './timeseries';

const t0 = Date.UTC(2025, 10, 2);
const timestamps = Array.from({ length: 365 }, (_, i) => new Date(t0 + i * DAY).toISOString());
const values = timestamps.map((_, i) => 50 + 10 * Math.sin(i / 20));
const expected = timestamps.map(() => 50);
const FULL = [timestamps[0]!.slice(0, 10), timestamps[364]!.slice(0, 10)];

function chart(onRangeChange = vi.fn()) {
  render(
    <TimeSeriesChart
      title="PZ-03 reading vs expected"
      width={600}
      height={200}
      timestamps={timestamps}
      unit="kPa"
      series={[
        { id: 'reading', label: 'Reading', values, role: 'primary' },
        { id: 'expected', label: 'Expected', values: expected, role: 'expected' },
      ]}
      band={{
        label: 'Typical range',
        low: expected.map((v) => v - 5),
        high: expected.map((v) => v + 5),
      }}
      residual={{ of: 'reading', minus: 'expected', sigma: 2.5 }}
      outsideOf="reading"
      onRangeChange={onRangeChange}
    />,
  );
  return onRangeChange;
}

const plot = () => screen.getByRole('img', { name: /PZ-03 reading vs expected\./ });
const range = () => [plot().getAttribute('data-view-start'), plot().getAttribute('data-view-end')];
const spanDays = (r: (string | null)[]) => (Date.parse(r[1]!) - Date.parse(r[0]!)) / DAY;

describe('TimeSeriesChart', () => {
  it('drag zooms to the dragged span; Reset zoom restores the full domain', async () => {
    const user = userEvent.setup();
    const onRange = chart();
    expect(range()).toEqual(FULL);
    expect(screen.getByRole('button', { name: 'Reset zoom' })).toBeDisabled();

    fireEvent.mouseDown(plot(), { button: 0, clientX: 150 });
    fireEvent.mouseMove(window, { clientX: 300 });
    fireEvent.mouseUp(window, { clientX: 300 });
    const zoomed = range();
    expect(zoomed).not.toEqual(FULL);
    expect(spanDays(zoomed)).toBeGreaterThan(80);
    expect(spanDays(zoomed)).toBeLessThan(120);
    expect(screen.getByText(/\(zoomed\)/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Reset zoom' }));
    expect(range()).toEqual(FULL);
    expect(onRange).toHaveBeenLastCalledWith([
      Date.parse(timestamps[0]!),
      Date.parse(timestamps[364]!),
    ]);
  });

  it('presets, keyboard zoom and double-click reset', async () => {
    const user = userEvent.setup();
    chart();
    await user.click(screen.getByRole('button', { name: '30 d' }));
    expect(screen.getByRole('button', { name: '30 d' })).toHaveAttribute('aria-pressed', 'true');
    expect(spanDays(range())).toBe(30);
    expect(range()[1]).toBe(FULL[1]);

    fireEvent.doubleClick(plot());
    expect(range()).toEqual(FULL);

    fireEvent.keyDown(plot(), { key: '+' });
    expect(Math.abs(spanDays(range()) - 182)).toBeLessThan(2);
    fireEvent.keyDown(plot(), { key: '0' });
    expect(range()).toEqual(FULL);
  });

  it('legend toggles hide a series', async () => {
    const user = userEvent.setup();
    chart();
    const btn = screen.getByRole('button', { name: 'Expected' });
    expect(btn).toHaveAttribute('aria-pressed', 'true');
    expect(document.querySelectorAll('.ts-line')).toHaveLength(2);
    await user.click(btn);
    expect(btn).toHaveAttribute('aria-pressed', 'false');
    expect(document.querySelectorAll('.ts-line')).toHaveLength(1);
  });
});

describe('timeseries helpers', () => {
  it('min/max decimation keeps extremes with far fewer points', () => {
    const n = 20_000;
    const t = Array.from({ length: n }, (_, i) => i);
    const v = t.map((i) => (i === 12_345 ? 999 : i === 777 ? -999 : Math.sin(i / 50)));
    const pts = decimate(t, v, 0, n - 1, (x) => (x / n) * 400, 400);
    expect(pts.length).toBeLessThanOrEqual(1600);
    const ys = pts.map((p) => p[1] ?? 0);
    expect(Math.max(...ys)).toBe(999);
    expect(Math.min(...ys)).toBe(-999);
  });

  it('clamps and zooms around an anchor; finds runs outside a band', () => {
    const full: [number, number] = [0, 100 * DAY];
    expect(clampView([-10 * DAY, 20 * DAY], full)).toEqual([0, 30 * DAY]);
    const z = zoomAt(full, 50 * DAY, 0.5, full);
    expect(z).toEqual([25 * DAY, 75 * DAY]);
    expect(zoomAt(z, 50 * DAY, 4, full)).toEqual(full);
    expect(outsideRuns([1, 9, 9, 1, null, 0], [0, 0, 0, 0, 0, 0.5], [5, 5, 5, 5, 5, 5])).toEqual([
      [1, 2],
      [5, 5],
    ]);
  });
});
