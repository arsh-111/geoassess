import { describe, expect, it } from 'vitest';
import { flush, memoryStore, Rejected, type FieldOp } from './queue';

const op = (id: string): FieldOp => ({
  id,
  assetId: 'a',
  kind: 'manual',
  code: 'PZ-01',
  reading: { timestamp: '2026-12-16T10:00:00Z', value: 1, reader_id: 'me' },
});

describe('field offline queue', () => {
  it('sends in order, drops rejected ops, stops and keeps the rest when offline', async () => {
    const store = memoryStore();
    for (const id of ['3', '1', '2', '4']) await store.put(op(id));
    const seen: string[] = [];
    const r = await flush(store, async (o) => {
      seen.push(o.id);
      if (o.id === '2') throw new Rejected('422: value out of range');
      if (o.id === '3') throw new TypeError('Failed to fetch');
    });
    expect(seen).toEqual(['1', '2', '3']);
    expect(r.sent).toBe(1);
    expect(r.rejected.map((x) => x.reason)).toEqual(['422: value out of range']);
    expect((await store.all()).map((o) => o.id).sort()).toEqual(['3', '4']);
    expect(r.pending).toBe(2);
    const again = await flush(store, async () => {});
    expect(again).toMatchObject({ sent: 2, pending: 0 });
  });
});
