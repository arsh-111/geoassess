import '@testing-library/jest-dom/vitest';
import { cleanup, configure } from '@testing-library/react';
import { afterAll, afterEach, beforeAll } from 'vitest';
import { resetRetrainJobs } from '../api/hooks/retrainJobs';
import { resetMockDb } from '../mocks/handlers';
import { server } from '../mocks/server';

// findBy* / waitFor default to 1 s, which times out under a loaded machine (full suite in
// parallel with pytest): R-review-13. vitest's testTimeout (15 s) still bounds each test.
configure({ asyncUtilTimeout: 10_000 });

beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
afterEach(() => {
  cleanup();
  resetRetrainJobs(); // app-level retrain tracker outlives components: stop its polling
  server.resetHandlers();
  resetMockDb();
});
afterAll(() => server.close());

// jsdom has no canvas: return no 2D context (components skip drawing) instead of logging
// "Not implemented" for every canvas.
Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', {
  configurable: true,
  value: () => null,
});
