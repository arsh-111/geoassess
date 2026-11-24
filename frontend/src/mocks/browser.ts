import { setupWorker } from 'msw/browser';
import { handlers, setMockLatency } from './handlers';

/** Started only in `npm run dev:mock` (Vite mode `mock`). */
export async function startMockWorker() {
  setMockLatency(150); // make loading states visible
  const worker = setupWorker(...handlers);
  await worker.start({ onUnhandledRequest: 'bypass', quiet: true });
}
