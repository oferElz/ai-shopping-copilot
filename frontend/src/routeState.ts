// Shapes of the router `location.state` values this app passes between pages.

/** Passed to `/chat/:id` after a chat was created from `/` with text in the composer. */
export interface ChatLocationState {
  initialMessage: string;
}

/** Passed to `/` when the app sends the user home with a message (e.g. a deleted chat). */
export interface HomeLocationState {
  notice: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

export function readInitialMessage(state: unknown): string | null {
  return isRecord(state) && typeof state.initialMessage === 'string' ? state.initialMessage : null;
}

export function readNotice(state: unknown): string | null {
  return isRecord(state) && typeof state.notice === 'string' ? state.notice : null;
}

export const CHAT_GONE_NOTICE = 'This chat no longer exists';
