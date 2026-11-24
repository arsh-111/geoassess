import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../api/client';
import type { SensorKindInfo } from '../../api/types';
import { sensorKinds, toKindInfo } from '../../mocks/fixtures';
import { renderWithProviders } from '../../test/utils';
import { SensorForm } from './SensorForm';
import { SettingsTab } from './SettingsTab';
import { emptyValues, suggestCode, validateSensor, valuesFromSensor } from './validation';
import { buildAsset, seeds } from '../../mocks/fixtures';

const kinds: SensorKindInfo[] = sensorKinds.map(toKindInfo);
const pos = { east: 1.5, north: -2, up: 10 };

describe('validateSensor', () => {
  it('accepts a valid create form and builds a SensorCreate body', () => {
    const v = { ...emptyValues(pos, kinds[0], ['PZ-01']), alertLevel: '120' };
    const res = validateSensor(v, 'create', ['PZ-01']);
    expect(res.errors).toEqual({});
    expect(res.create).toMatchObject({
      kind: 'piezometer',
      code: 'PZ-02',
      position: pos,
      alert_level: 120,
    });
  });

  it('rejects bad code, duplicates, missing kind and non-numeric positions', () => {
    const v = { ...emptyValues(pos), code: 'pz1', east: '', north: 'abc' };
    const { errors } = validateSensor(v, 'create');
    expect(errors.kind).toBeDefined();
    expect(errors.code).toMatch(/PZ-07/);
    expect(errors.east).toBe('Required');
    expect(errors.north).toBe('Must be a number');
    expect(
      validateSensor({ ...emptyValues(pos, kinds[0]), code: 'PZ-01' }, 'create', ['PZ-01']).errors
        .code,
    ).toMatch(/already exists/);
  });

  it('enforces contract string lengths', () => {
    const v = { ...emptyValues(pos, kinds[0]), zone: 'z'.repeat(41), description: 'd'.repeat(201) };
    const { errors } = validateSensor(v, 'create');
    expect(errors.zone).toBeDefined();
    expect(errors.description).toBeDefined();
  });

  it('suggests the next free code', () => {
    expect(suggestCode('PZ', ['PZ-01', 'PZ-02', 'PZ-04'])).toBe('PZ-03');
  });
});

describe('SensorForm', () => {
  it('shows inline errors and does not submit invalid input', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    renderWithProviders(
      <SensorForm
        mode="create"
        initial={emptyValues(pos)}
        kinds={kinds}
        existingCodes={[]}
        pending={false}
        serverError={null}
        submitLabel="Add instrument"
        onCancel={() => undefined}
        onSubmit={onSubmit}
      />,
    );
    await user.click(screen.getByRole('button', { name: 'Add instrument' }));
    expect(screen.getByText('Choose an instrument kind')).toBeInTheDocument();
    expect(onSubmit).not.toHaveBeenCalled();

    await user.selectOptions(screen.getByLabelText('Kind'), 'inclinometer');
    // Code auto-suggested from the kind prefix, drivers defaulted from the kind.
    expect(screen.getByLabelText('Code')).toHaveValue('IN-01');
    expect(screen.getByRole('checkbox', { name: 'Rainfall' })).toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Add instrument' }));
    expect(onSubmit).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: 'inclinometer',
        code: 'IN-01',
        position: pos,
        drivers: ['rainfall'],
      }),
    );
  });

  it('maps 422 problem field errors to the matching inputs', () => {
    const err = new ApiError(422, {
      title: 'Validation error',
      status: 422,
      detail: 'bad',
      errors: [{ loc: ['body', 'position', 'east'], msg: 'east out of range' }],
    } as never);
    renderWithProviders(
      <SensorForm
        mode="create"
        initial={emptyValues(pos, kinds[0])}
        kinds={kinds}
        existingCodes={[]}
        pending={false}
        serverError={err}
        submitLabel="Add instrument"
        onCancel={() => undefined}
        onSubmit={() => undefined}
      />,
    );
    expect(screen.getByText('east out of range')).toBeInTheDocument();
    expect(screen.getByLabelText('East')).toHaveAttribute('aria-invalid', 'true');
  });
});

describe('SettingsTab', () => {
  const dam = buildAsset(seeds[0]!, 0);
  const sensor = (code: string) => dam.sensors.find((s) => s.code === code)!;

  it('saves edits (disabled until dirty)', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <SettingsTab
        assetId="alpine-dam"
        assetType="dam"
        sensor={sensor('PZ-01')}
        onDeleted={() => undefined}
      />,
    );
    const save = screen.getByRole('button', { name: 'Save changes' });
    expect(save).toBeDisabled();
    await user.clear(screen.getByLabelText('Zone'));
    await user.type(screen.getByLabelText('Zone'), 'Upstream shell');
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled(),
    );
  });

  it('asks for confirmation and shows the 409 explanation when the sensor is a driver', async () => {
    const user = userEvent.setup();
    const onDeleted = vi.fn();
    renderWithProviders(
      <SettingsTab
        assetId="alpine-dam"
        assetType="dam"
        sensor={sensor('RL-01')}
        onDeleted={onDeleted}
      />,
    );
    await user.click(screen.getByRole('button', { name: 'Delete…' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Delete RL-01?' });
    expect(dialog).toHaveTextContent(/all of its readings/);
    await user.click(within(dialog).getByRole('button', { name: 'Delete RL-01' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      /Sensor in use.*water body level/,
    );
    expect(onDeleted).not.toHaveBeenCalled();
  });

  it('deletes a regular sensor after confirmation', async () => {
    const user = userEvent.setup();
    const onDeleted = vi.fn();
    renderWithProviders(
      <SettingsTab
        assetId="alpine-dam"
        assetType="dam"
        sensor={sensor('PZ-04')}
        onDeleted={onDeleted}
      />,
    );
    await user.click(screen.getByRole('button', { name: 'Delete…' }));
    await user.click(screen.getByRole('button', { name: 'Delete PZ-04' }));
    await waitFor(() => expect(onDeleted).toHaveBeenCalled());
  });

  it('prefills from the sensor', () => {
    expect(valuesFromSensor(sensor('PZ-01'))).toMatchObject({
      code: 'PZ-01',
      east: '-60',
      zone: 'Core',
    });
  });
});
