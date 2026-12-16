import { describe, expect, it } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { WhatIfResult, ZoneState } from '../../api/types';
import { buildAsset, seeds } from '../../mocks/fixtures';
import { buildAlerts } from '../../mocks/analyticsFixtures';
import { AckDialog } from '../asset/AlertsView';
import { renderWithProviders } from '../../test/utils';
import { OriginBadge } from './OriginBadge';
import { WhatIfTab } from './WhatIfTab';
import { defaultForm, headline, validate, withDriver } from './whatif';
import { criticalityText, zoneText, zoneTone } from './zones';

const DAM = 'alpine-dam';
const damSensors = buildAsset(seeds[0]!, 0).sensors;

describe('what-if helpers', () => {
  it('defaults to a reservoir rise and validates the form', () => {
    const f = defaultForm(['rainfall', 'water_level']);
    expect(f).toMatchObject({ driver: 'water_level', mode: 'offset', value: '2', days: '30' });
    expect(validate(f).body).toEqual({
      adjustments: [{ driver: 'water_level', mode: 'offset', value: 2, ramp: true }],
      days: 30,
    });
    expect(withDriver(f, 'rainfall')).toMatchObject({ mode: 'scale', value: '2' });
    const bad = validate({ ...f, value: 'x', days: '0' });
    expect(bad.body).toBeNull();
    expect(Object.keys(bad.errors).sort()).toEqual(['days', 'value']);
    expect(validate({ ...f, mode: 'scale', value: '-1' }).errors.value).toMatch(/negative/);
  });

  it('headline states scenario, unchanged-driver prediction and interval', () => {
    const r = {
      unit: 'kPa',
      days: 30,
      coverage: 0.9,
      points: [{ t: 'x', scenario: 12, baseline: 10, lower: 11, upper: 13 }],
    } as unknown as WhatIfResult;
    expect(headline(r)).toBe(
      'After 30 days: 12.00 kPa (drivers unchanged 10.00 kPa, +2.00 kPa); 90 % interval 11.00 to 13.00 kPa.',
    );
  });
});

describe('zones', () => {
  const zone = (p: Partial<ZoneState>): ZoneState =>
    ({
      zone: 'core',
      sensor_codes: [],
      statistical_signal: 'OK',
      design_level: null,
      design_rank: null,
      early_warning: [],
      ...p,
    }) as unknown as ZoneState;

  it('takes the worse signal and names each one', () => {
    expect(criticalityText(zone({}))).toBeNull();
    expect(
      criticalityText(
        zone({
          criticality: 61.6,
          criticality_band: 'high',
          criticality_parts: { design: 0.667, statistical: 0.5 },
        }),
      ),
    ).toBe('Criticality 62 (high): TARP 0.67, statistical 0.50');
    expect(zoneTone(zone({}))).toBe('normal');
    expect(zoneTone(zone({ early_warning: ['PZ-03'] }))).toBe('warning');
    expect(zoneTone(zone({ statistical_signal: 'ALERT' }))).toBe('critical');
    expect(zoneText(zone({ statistical_signal: 'WATCH', early_warning: ['PZ-03'] }))).toBe(
      'core · statistical watch · shift: PZ-03',
    );
  });
});

describe('OriginBadge', () => {
  it('distinguishes external from synthetic data', () => {
    const { rerender } = render(
      <OriginBadge asset={{ data_origin: 'synthetic', source_ref: '' }} />,
    );
    expect(screen.getByText('Synthetic')).toBeInTheDocument();
    rerender(<OriginBadge asset={{ data_origin: 'external', source_ref: 'USGS 0123' }} />);
    expect(screen.getByText('External data')).toHaveAttribute(
      'title',
      expect.stringContaining('USGS 0123'),
    );
  });
});

describe('WhatIfTab', () => {
  it('runs the default scenario and shows the result', async () => {
    const sensor = damSensors.find((s) => s.role === 'response')!;
    renderWithProviders(<WhatIfTab assetId={DAM} sensor={sensor} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Run scenario' }));
    const result = await screen.findByRole('region', { name: 'Scenario result' });
    expect(result).toHaveTextContent(/After 30 days:/);
  });

  it('is not offered for driver instruments', () => {
    const driver = damSensors.find((s) => s.role === 'driver')!;
    renderWithProviders(<WhatIfTab assetId={DAM} sensor={driver} />);
    expect(screen.getByText(/applies to response instruments/)).toBeInTheDocument();
  });
});

describe('AckDialog field check', () => {
  it('requires a cause, then records it', async () => {
    const episode = buildAlerts(DAM, damSensors).episodes.find((e) => e.acknowledged)!;
    let closed = false;
    renderWithProviders(
      <AckDialog assetId={DAM} episode={episode} verify onClose={() => (closed = true)} />,
    );
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Record field check' }));
    expect(within(dialog).getByText('Choose what the inspection found')).toBeInTheDocument();
    await userEvent.selectOptions(
      within(dialog).getByLabelText(/Field verification/),
      'instrument',
    );
    const name = within(dialog).getByLabelText(/name/i);
    await userEvent.clear(name);
    await userEvent.type(name, 'Field engineer');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Record field check' }));
    await waitFor(() => expect(closed).toBe(true));
  });
});
