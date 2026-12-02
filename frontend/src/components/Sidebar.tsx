// The chat list: "New chat" and every past chat, newest first.
import { NavLink } from 'react-router';
import type { ChatSummary } from '../api/client.ts';
import { errorText } from '../api/errorText.ts';

interface Props {
  chats: ChatSummary[] | undefined;
  isLoading: boolean;
  error: unknown;
  onNewChat: () => void;
  creating: boolean;
  /** Called after a chat link is followed (closes the drawer on narrow screens). */
  onNavigate?: () => void;
}

function newestFirst(chats: ChatSummary[]): ChatSummary[] {
  return [...chats].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));
}

export function Sidebar({ chats, isLoading, error, onNewChat, creating, onNavigate }: Props) {
  return (
    <nav aria-label="Chats" className="flex h-full flex-col gap-3 p-3">
      <button
        type="button"
        data-testid="new-chat-button"
        onClick={onNewChat}
        disabled={creating}
        className="rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
      >
        + New chat
      </button>

      {isLoading && <p className="px-1 text-sm text-slate-500">Loading chats…</p>}
      {error !== null && error !== undefined && (
        <p role="alert" className="px-1 text-sm text-red-700">
          {errorText(error)}
        </p>
      )}
      {chats && chats.length === 0 && <p className="px-1 text-sm text-slate-500">No chats yet.</p>}

      {chats && chats.length > 0 && (
        <ul className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto">
          {newestFirst(chats).map((chat) => (
            <li key={chat.id}>
              <NavLink
                to={`/chat/${chat.id}`}
                data-testid="chat-list-item"
                onClick={onNavigate}
                title={chat.title}
                className={({ isActive }) =>
                  `block truncate rounded-lg px-3 py-2 text-sm ${
                    isActive ? 'bg-slate-200 font-medium text-slate-900' : 'text-slate-700 hover:bg-slate-100'
                  }`
                }
              >
                {chat.title}
              </NavLink>
            </li>
          ))}
        </ul>
      )}
    </nav>
  );
}
