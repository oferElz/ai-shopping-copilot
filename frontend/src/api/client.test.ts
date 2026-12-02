// Tests for the API client's error handling.
import { http, HttpResponse } from 'msw';
import { describe, expect, test } from 'vitest';
import { server } from '../mocks/server.ts';
import { ApiError, getChat } from './client.ts';
import { errorText } from './errorText.ts';

/** `code` is a plain string on purpose: the client must cope with codes it doesn't know. */
function answerGetChat(status: number, body: { code: string; message: string }) {
  server.use(http.get('*/api/chats/:chatId', () => HttpResponse.json(body, { status })));
}

describe('api client errors', () => {
  test('a not_found body (unknown route) keeps its code and has its own text', async () => {
    answerGetChat(404, { code: 'not_found', message: 'Not found.' });

    const error = await getChat('x').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 404, code: 'not_found', message: 'Not found.' });
    expect(errorText(error)).toBe('That request is not available. Please reload the page and try again.');
  });

  test('an unknown code becomes internal_error', async () => {
    answerGetChat(418, { code: 'teapot', message: 'No.' });

    await expect(getChat('x')).rejects.toMatchObject({ status: 418, code: 'internal_error' });
  });
});
