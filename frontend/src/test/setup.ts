// Vitest setup: MSW server lifecycle and a clean mock database per test.
import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterAll, afterEach, beforeAll } from 'vitest';
import { mockDb } from '../mocks/db.ts';
import { server } from '../mocks/server.ts';

beforeAll(() => {
  server.listen({ onUnhandledFrame: 'error' });
});

afterEach(() => {
  cleanup();
  server.resetHandlers();
  mockDb.reset();
});

afterAll(() => {
  server.close();
});
