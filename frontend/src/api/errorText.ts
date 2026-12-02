// User-facing text for every API error code and for network failures.
import { isApiError, type ErrorCode } from './client.ts';

const TEXT: Record<ErrorCode, string> = {
  rate_limited: 'The assistant is busy right now. Please try again in a minute.',
  llm_unavailable: 'The assistant is unavailable right now. Please try again later.',
  catalog_unavailable: 'The product catalog is unavailable right now. Please try again later.',
  storage_unavailable: 'Chat storage is unavailable right now. Please try again later.',
  storage_full: 'Storage is full, so your message could not be saved.',
  chat_not_found: 'This chat no longer exists.',
  validation_error: 'That message could not be sent. Please check it and try again.',
  not_found: 'That request is not available. Please reload the page and try again.',
  interrupted: 'This reply was interrupted. Please try again.',
  internal_error: 'Something went wrong. Please try again.',
};

export const NETWORK_ERROR_TEXT = 'Could not reach the server. Check your connection and try again.';

export function errorCodeText(code: ErrorCode | null | undefined): string {
  return TEXT[code ?? 'internal_error'];
}

/** User-facing text for any thrown error. */
export function errorText(error: unknown): string {
  if (!isApiError(error)) return TEXT.internal_error;
  if (error.status === 0) return NETWORK_ERROR_TEXT;
  return TEXT[error.code];
}
