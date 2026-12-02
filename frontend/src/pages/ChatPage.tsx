// `/chat/:chatId`: an open chat, its messages and the message box.
import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Navigate, useLocation, useNavigate, useParams } from 'react-router';
import { isApiError } from '../api/client.ts';
import { errorText } from '../api/errorText.ts';
import { Composer } from '../components/Composer.tsx';
import { ErrorBanner } from '../components/ErrorBanner.tsx';
import { MessageList } from '../components/MessageList.tsx';
import { useChat } from '../hooks/useChat.ts';
import { useSendMessage } from '../hooks/useSendMessage.ts';
import { chatsKey } from '../queryClient.ts';
import { CHAT_GONE_NOTICE, readInitialMessage, type HomeLocationState } from '../routeState.ts';

/** `/chat/:chatId`. Keyed by id, so the draft and errors never leak between chats. */
export function ChatRoute() {
  const { chatId } = useParams();
  if (!chatId) return <Navigate to="/" replace />;
  return <ChatPage key={chatId} chatId={chatId} />;
}

/** Only a missing chat leads home. `not_found` means an unknown route, not a deleted chat. */
function isChatGone(error: unknown): boolean {
  return isApiError(error) && error.code === 'chat_not_found';
}

function ChatPage({ chatId }: { chatId: string }) {
  const chat = useChat(chatId);
  const { mutate, isPending: sending, error: sendError, reset } = useSendMessage(chatId);
  const [draft, setDraft] = useState('');
  // Increased on every new message the user sends here; the groups use it in their `key`, so
  // a "View all" grid goes back to the carousel. Screen-only state.
  const [groupResetKey, setGroupResetKey] = useState(0);
  const queryClient = useQueryClient();
  const location = useLocation();
  const navigate = useNavigate();
  const initialSent = useRef(false);

  const sendText = useCallback(
    (text: string) => {
      // Keep what the user typed if the send fails (unless they already typed something new).
      mutate({ content: text }, { onError: () => setDraft((current) => current || text) });
    },
    [mutate],
  );

  // A chat created from `/` arrives with the text to send.
  const initialMessage = readInitialMessage(location.state);
  useEffect(() => {
    if (!initialMessage || initialSent.current) return;
    initialSent.current = true;
    void navigate(location.pathname, { replace: true, state: null });
    sendText(initialMessage);
  }, [initialMessage, location.pathname, navigate, sendText]);

  const notFound = isChatGone(chat.error) || isChatGone(sendError);
  useEffect(() => {
    if (notFound) void queryClient.invalidateQueries({ queryKey: chatsKey });
  }, [notFound, queryClient]);

  if (notFound) {
    const state: HomeLocationState = { notice: CHAT_GONE_NOTICE };
    return <Navigate to="/" replace state={state} />;
  }

  function submit(text: string) {
    setDraft('');
    setGroupResetKey((key) => key + 1);
    sendText(text);
  }

  const data = chat.data;

  return (
    <main className="flex min-h-0 flex-1 flex-col">
      {sendError && <ErrorBanner message={errorText(sendError)} onDismiss={reset} />}
      {!sendError && chat.error && (
        <ErrorBanner
          message={errorText(chat.error)}
          action={{ label: 'Try again', onClick: () => void chat.refetch() }}
        />
      )}
      {data && (
        <h1 className="truncate border-b border-slate-200 bg-white px-4 py-3 font-semibold">{data.title}</h1>
      )}
      {/* The only area that scrolls. `relative` makes it the containing block of everything
          inside, so an absolutely positioned descendant (an `sr-only` label, an overlay) is
          clipped and scrolls with the messages; without it, such an element is placed against
          the page and makes the page itself taller than the window. */}
      <div className="relative min-h-0 flex-1 overflow-y-auto p-4">
        {chat.isPending && <p className="text-slate-500">Loading chat…</p>}
        {data && data.messages.length === 0 && (
          <p className="text-slate-500">Describe what you are looking for to get started.</p>
        )}
        {data && (
          <MessageList
            messages={data.messages}
            retrying={sending}
            groupResetKey={groupResetKey}
            onRetry={(user) => mutate({ content: user.content, retryOfMessageId: user.id })}
          />
        )}
      </div>
      <Composer value={draft} onChange={setDraft} onSubmit={submit} disabled={sending || !data} />
    </main>
  );
}
