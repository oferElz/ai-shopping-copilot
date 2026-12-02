// The only module that talks HTTP. Every type comes from the generated OpenAPI types.
import type { components } from './types.gen.ts';

type Schemas = components['schemas'];

export type ChatSummary = Schemas['ChatSummary'];
export type ChatDetail = Schemas['ChatDetail'];
export type ChatListResponse = Schemas['ChatListResponse'];
export type MessageOut = Schemas['MessageOut'];
export type ProductCard = Schemas['ProductCard'];
export type ProductGroup = Schemas['ProductGroup'];
export type StorageNotice = Schemas['StorageNotice'];
export type SendMessageRequest = Schemas['SendMessageRequest'];
export type SendMessageResponse = Schemas['SendMessageResponse'];
export type ErrorResponse = Schemas['ErrorResponse'];
export type ErrorCode = ErrorResponse['code'];

export type SearchFilters = Schemas['SearchFilters'];

// A Record (not a list), so a code added to the generated types is a compile error until it is
// listed here and recognized at run time.
const ERROR_CODES: Record<ErrorCode, true> = {
  validation_error: true,
  chat_not_found: true,
  rate_limited: true,
  llm_unavailable: true,
  catalog_unavailable: true,
  storage_unavailable: true,
  storage_full: true,
  internal_error: true,
  not_found: true,
  interrupted: true,
};

function isErrorCode(value: unknown): value is ErrorCode {
  return typeof value === 'string' && Object.hasOwn(ERROR_CODES, value);
}

/** Every failed call throws this. A network failure has `status: 0`, `code: "internal_error"`. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: ErrorCode;

  constructor(status: number, code: ErrorCode, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

async function toApiError(response: Response): Promise<ApiError> {
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    // Not JSON (e.g. a proxy error page): fall through to a generic error.
  }
  if (typeof body === 'object' && body !== null) {
    const { code, message } = body as Record<string, unknown>;
    if (isErrorCode(code)) {
      return new ApiError(
        response.status,
        code,
        typeof message === 'string' ? message : 'Request failed.',
      );
    }
  }
  return new ApiError(response.status, 'internal_error', `Request failed (${response.status}).`);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    // Absolute URL on the page's own origin: the Vite dev server proxies /api to the backend,
    // and Node's fetch (used under jsdom in tests) rejects relative URLs.
    response = await fetch(new URL(path, window.location.origin), {
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      },
    });
  } catch {
    throw new ApiError(0, 'internal_error', 'Could not reach the server.');
  }
  if (!response.ok) throw await toApiError(response);
  return (await response.json()) as T;
}

export function listChats(): Promise<ChatListResponse> {
  return request<ChatListResponse>('/api/chats');
}

export function createChat(): Promise<ChatSummary> {
  return request<ChatSummary>('/api/chats', { method: 'POST' });
}

export function getChat(chatId: string): Promise<ChatDetail> {
  return request<ChatDetail>(`/api/chats/${encodeURIComponent(chatId)}`);
}

export function sendMessage(chatId: string, body: SendMessageRequest): Promise<SendMessageResponse> {
  return request<SendMessageResponse>(`/api/chats/${encodeURIComponent(chatId)}/messages`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
}
