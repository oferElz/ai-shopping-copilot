// MSW handlers for the four API endpoints, backed by the in-memory mock database.
import { delay, http, HttpResponse, type RequestHandler } from 'msw';
import type { ErrorResponse, SendMessageRequest } from '../api/client.ts';
import { MockApiError, mockDb } from './db.ts';

// MSW handlers for the 4 endpoints, backed by the in-memory `mockDb`. Used by the unit tests
// (src/mocks/server.ts) and by `npm run dev:mock` (src/mocks/browser.ts).
//
// In `dev:mock`, a message containing "busy" fails with 429 so the retry flow can be tried by hand.

const LATENCY_MS = import.meta.env.MODE === 'test' ? 0 : 700;

function errorResponse(error: unknown): HttpResponse<ErrorResponse> {
  if (error instanceof MockApiError) {
    return HttpResponse.json({ code: error.code, message: error.message }, { status: error.status });
  }
  return HttpResponse.json({ code: 'internal_error', message: 'Something went wrong.' }, { status: 500 });
}

function isSendBody(value: unknown): value is SendMessageRequest {
  return typeof value === 'object' && value !== null && typeof (value as { content?: unknown }).content === 'string';
}

export const handlers: RequestHandler[] = [
  http.get('*/api/chats', () => HttpResponse.json(mockDb.listChats())),

  http.post('*/api/chats', () => HttpResponse.json(mockDb.createChat(), { status: 201 })),

  http.get<{ chatId: string }>('*/api/chats/:chatId', ({ params }) => {
    try {
      return HttpResponse.json(mockDb.getChat(params.chatId));
    } catch (error) {
      return errorResponse(error);
    }
  }),

  http.post<{ chatId: string }>('*/api/chats/:chatId/messages', async ({ params, request }) => {
    const body: unknown = await request.json().catch(() => null);
    if (!isSendBody(body)) {
      return HttpResponse.json({ code: 'validation_error', message: 'Invalid request.' }, { status: 422 });
    }
    await delay(LATENCY_MS);
    if (import.meta.env.MODE !== 'test' && body.content.toLowerCase().includes('busy') && !body.retry_of_message_id) {
      mockDb.failNextReply('rate_limited');
    }
    try {
      return HttpResponse.json(mockDb.sendMessage(params.chatId, body));
    } catch (error) {
      return errorResponse(error);
    }
  }),
];
