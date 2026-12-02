// The messages of a chat, scrolled to the newest, with Retry on a failed last reply.
import { useEffect, useRef } from 'react';
import type { MessageOut } from '../api/client.ts';
import { MessageBubble } from './MessageBubble.tsx';

interface Props {
  messages: MessageOut[];
  onRetry: (userMessage: MessageOut) => void;
  retrying: boolean;
  /** Changes when the user sends a new message: every group returns to the carousel. */
  groupResetKey: number;
}

/** The failed reply can be retried only when it directly follows the chat's last user message. */
function retryTarget(messages: MessageOut[]): { reply: MessageOut; user: MessageOut } | null {
  const reply = messages.at(-1);
  const user = messages.at(-2);
  if (reply?.role === 'assistant' && reply.status === 'failed' && user?.role === 'user') {
    return { reply, user };
  }
  return null;
}

export function MessageList({ messages, onRetry, retrying, groupResetKey }: Props) {
  const endRef = useRef<HTMLDivElement>(null);
  const last = messages.at(-1);

  // Keep the newest message in view whenever one is added or a reply changes state.
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: 'end' });
  }, [messages.length, last?.status]);

  const target = retryTarget(messages);

  return (
    <div className="flex flex-col gap-4">
      {messages.map((message) => (
        <MessageBubble
          key={message.id}
          message={message}
          retrying={retrying}
          groupResetKey={groupResetKey}
          onRetry={target?.reply.id === message.id ? () => onRetry(target.user) : undefined}
        />
      ))}
      <div ref={endRef} />
    </div>
  );
}
