// One chat message: its text, its status (searching, failed) and its product groups.
import type { MessageOut } from '../api/client.ts';
import { errorCodeText } from '../api/errorText.ts';
import { ReplyGroups } from './ReplyGroups.tsx';

interface Props {
  message: MessageOut;
  /** Given only for the failed reply that can be retried (the chat's last one). */
  onRetry?: (() => void) | undefined;
  retrying?: boolean;
  /** Part of every group's `key`: a new value remounts the groups, back to the carousel. */
  groupResetKey?: number;
}

export function MessageBubble({ message, onRetry, retrying = false, groupResetKey = 0 }: Props) {
  if (message.role === 'user') {
    return (
      <div data-testid="message-user" className="flex justify-end">
        <p className="max-w-[85%] rounded-2xl rounded-br-sm bg-slate-900 px-4 py-2 whitespace-pre-wrap text-white">
          {message.content}
        </p>
      </div>
    );
  }

  return (
    <div data-testid="message-assistant" className="flex flex-col items-start">
      {message.status === 'pending' && (
        <p role="status" className="rounded-2xl rounded-bl-sm bg-slate-100 px-4 py-2 text-slate-600">
          <span className="animate-pulse">Searching…</span>
        </p>
      )}

      {message.status === 'failed' && (
        <div className="flex max-w-[85%] flex-wrap items-center gap-3 rounded-2xl rounded-bl-sm border border-red-200 bg-red-50 px-4 py-2 text-red-800">
          <p>{errorCodeText(message.error_code)}</p>
          {onRetry && (
            <button
              type="button"
              data-testid="message-retry"
              onClick={onRetry}
              disabled={retrying}
              className="rounded-md border border-red-300 bg-white px-3 py-1 text-sm font-medium text-red-800 hover:bg-red-100 disabled:opacity-50"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {message.status === 'completed' && (
        <div className="w-full">
          {message.content && (
            <p className="max-w-[85%] rounded-2xl rounded-bl-sm bg-slate-100 px-4 py-2 whitespace-pre-wrap text-slate-900">
              {message.content}
            </p>
          )}
          <ReplyGroups groups={message.groups} groupResetKey={groupResetKey} />
        </div>
      )}
    </div>
  );
}
