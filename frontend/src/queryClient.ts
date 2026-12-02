// TanStack Query setup: the cache keys and the retry policy.
import { QueryClient } from '@tanstack/react-query';
import { isApiError } from './api/client.ts';

export const chatsKey = ['chats'] as const;
export const chatKey = (chatId: string) => ['chat', chatId] as const;

/** Client errors (4xx) will not change on retry; network and 5xx errors get two more tries. */
function shouldRetry(failureCount: number, error: unknown): boolean {
  if (isApiError(error) && error.status >= 400 && error.status < 500) return false;
  return failureCount < 2;
}

export function createQueryClient(options: { retry?: boolean } = {}): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: options.retry === false ? false : shouldRetry },
      // Sending a message is not idempotent: never retry a mutation automatically.
      mutations: { retry: false },
    },
  });
}
