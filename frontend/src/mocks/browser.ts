// MSW worker for `npm run dev:mock`: the UI runs against the in-memory mock API.
import { setupWorker } from 'msw/browser';
import { handlers } from './handlers.ts';

export const worker = setupWorker(...handlers);
