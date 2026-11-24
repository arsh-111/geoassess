import { renderHook, waitFor, act } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { server } from '../../mocks/server';
import { testClient, wrapper } from '../../test/utils';
import { ApiError } from '../client';
import { qk } from '../keys';
import type { Sensor } from '../types';
import { useAssets, useAsset } from './assets';
import { useTimeline } from './analytics';
import { useCreateSensor, useDeleteSensor, useSensors } from './sensors';

describe('API hooks against MSW', () => {
  it('useAssets returns the AssetPage envelope', async () => {
    const client = testClient();
    const { result } = renderHook(() => useAssets(), { wrapper: wrapper(client) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(result.current.data?.total).toBe(5);
    expect(result.current.data?.items.map((a) => a.type).sort()).toEqual([
      'airport',
      'dam',
      'lake',
      'metro_station',
      'mine',
    ]);
  });

  it('turns a 404 problem+json into an ApiError with title/detail', async () => {
    const client = testClient();
    const { result } = renderHook(() => useAsset('nope'), { wrapper: wrapper(client) });
    await waitFor(() => expect(result.current.isError).toBe(true));
    const err = result.current.error as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(404);
    expect(err.problem.title).toBe('Asset not found');
    expect(err.message).toMatch(/nope/);
  });

  it('timeline has one residual series per response sensor aligned with timestamps', async () => {
    const client = testClient();
    const { result } = renderHook(() => useTimeline('alpine-dam'), { wrapper: wrapper(client) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    const t = result.current.data!;
    for (const series of Object.values(t.residual_z))
      expect(series).toHaveLength(t.timestamps.length);
    expect(t.residual_z['RL-01']).toBeUndefined();
  });

  it('useCreateSensor adds optimistically, then replaces with the server sensor', async () => {
    const client = testClient();
    const { result } = renderHook(
      () => ({ list: useSensors('alpine-dam'), create: useCreateSensor('alpine-dam') }),
      { wrapper: wrapper(client) },
    );
    await waitFor(() => expect(result.current.list.isSuccess).toBe(true));
    const before = result.current.list.data!.length;
    act(() => {
      result.current.create.mutate({ kind: 'piezometer', position: { east: 1, north: 2, up: 3 } });
    });
    await waitFor(() =>
      expect(client.getQueryData<Sensor[]>(qk.sensors('alpine-dam'))?.length).toBe(before + 1),
    );
    await waitFor(() => expect(result.current.create.isSuccess).toBe(true));
    expect(result.current.create.data?.code).toBe('PZ-05');
    await waitFor(() =>
      expect(result.current.list.data?.some((s) => s.code === 'PZ-05')).toBe(true),
    );
    expect(result.current.list.data).toHaveLength(before + 1);
  });

  it('useCreateSensor rolls back and exposes a 409 duplicate-code problem', async () => {
    const client = testClient();
    const { result } = renderHook(
      () => ({ list: useSensors('alpine-dam'), create: useCreateSensor('alpine-dam') }),
      { wrapper: wrapper(client) },
    );
    await waitFor(() => expect(result.current.list.isSuccess).toBe(true));
    const before = result.current.list.data!.length;
    act(() => {
      result.current.create.mutate({
        kind: 'piezometer',
        code: 'PZ-01',
        position: { east: 0, north: 0, up: 0 },
      });
    });
    await waitFor(() => expect(result.current.create.isError).toBe(true));
    expect((result.current.create.error as ApiError).status).toBe(409);
    expect(client.getQueryData<Sensor[]>(qk.sensors('alpine-dam'))).toHaveLength(before);
  });

  it('useDeleteSensor removes the sensor from the cached list', async () => {
    const client = testClient();
    const { result } = renderHook(
      () => ({ list: useSensors('alpine-dam'), del: useDeleteSensor('alpine-dam') }),
      { wrapper: wrapper(client) },
    );
    await waitFor(() => expect(result.current.list.isSuccess).toBe(true));
    act(() => result.current.del.mutate('PZ-04'));
    await waitFor(() => expect(result.current.del.isSuccess).toBe(true));
    await waitFor(() =>
      expect(result.current.list.data?.some((s) => s.code === 'PZ-04')).toBe(false),
    );
  });

  it('handles a non-problem 500 body', async () => {
    server.use(http.get('*/api/v1/assets', () => HttpResponse.text('boom', { status: 500 })));
    const client = testClient();
    const { result } = renderHook(() => useAssets(), { wrapper: wrapper(client) });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect((result.current.error as ApiError).status).toBe(500);
  });
});
