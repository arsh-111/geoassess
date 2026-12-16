import type { InspectionCreate, ManualReading } from '../../api/types';

/**
 * v0.8 offline queue for field work: manual readings and inspections (with photos) are saved
 * on the device first and sent in order when the network is back. Stored in IndexedDB so
 * photos (Blobs) survive a reload; tests use the in-memory store.
 */
export type FieldOp =
  | { id: string; assetId: string; kind: 'manual'; code: string; reading: ManualReading }
  | {
      id: string;
      assetId: string;
      kind: 'inspection';
      inspection: InspectionCreate;
      photos: Blob[];
    };

export interface OpStore {
  all(): Promise<FieldOp[]>;
  put(op: FieldOp): Promise<void>;
  remove(id: string): Promise<void>;
}

export function memoryStore(): OpStore {
  const ops = new Map<string, FieldOp>();
  return {
    all: async () => [...ops.values()],
    put: async (op) => void ops.set(op.id, op),
    remove: async (id) => void ops.delete(id),
  };
}

const DB = 'sensorsense-field';
const STORE = 'ops';

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE, { keyPath: 'id' });
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function tx<T>(mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return openDb().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const req = fn(db.transaction(STORE, mode).objectStore(STORE));
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      }),
  );
}

export function idbStore(): OpStore {
  return {
    // ids start with a timestamp, so key order is creation order
    all: () => tx('readonly', (s) => s.getAll() as IDBRequest<FieldOp[]>),
    put: (op) => tx('readwrite', (s) => s.put(op)).then(() => undefined),
    remove: (id) => tx('readwrite', (s) => s.delete(id)).then(() => undefined),
  };
}

export function newOpId(): string {
  return `${Date.now().toString(36).padStart(9, '0')}-${Math.random().toString(36).slice(2, 8)}`;
}

/** Thrown by a sender when the server rejected the operation (it will never succeed). */
export class Rejected extends Error {}

/**
 * Send queued operations oldest first. A network failure stops the flush and keeps the rest
 * for later; a rejection drops that operation and reports it.
 */
export async function flush(
  store: OpStore,
  send: (op: FieldOp) => Promise<void>,
): Promise<{ sent: number; rejected: { op: FieldOp; reason: string }[]; pending: number }> {
  const ops = (await store.all()).sort((a, b) => a.id.localeCompare(b.id));
  let sent = 0;
  const rejected: { op: FieldOp; reason: string }[] = [];
  for (const op of ops) {
    try {
      await send(op);
      sent += 1;
    } catch (err) {
      if (!(err instanceof Rejected)) break; // offline or server down: keep the rest
      rejected.push({ op, reason: err.message });
    }
    await store.remove(op.id);
  }
  return { sent, rejected, pending: (await store.all()).length };
}
