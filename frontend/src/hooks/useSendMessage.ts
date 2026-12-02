// Sends a message or a retry, with an optimistic update of the chat in the cache.
import { useMutation, useQueryClient } from '@tanstack/react-query';
import {
  sendMessage,
  type ChatDetail,
  type MessageOut,
  type SendMessageResponse,
} from '../api/client.ts';
import { chatKey, chatsKey } from '../queryClient.ts';

export interface SendVariables {
  content: string;
  /** Set when retrying a failed reply: the id of the chat's last user message. */
  retryOfMessageId?: string;
}

interface SendContext {
  previous: ChatDetail | undefined;
}

export const OPTIMISTIC_PREFIX = 'optimistic-';

function optimisticMessages(chatId: string, content: string): MessageOut[] {
  const now = new Date().toISOString();
  const base = { chat_id: chatId, groups: [], error_code: null, created_at: now };
  return [
    { ...base, id: `${OPTIMISTIC_PREFIX}user`, role: 'user', content, status: 'completed' },
    { ...base, id: `${OPTIMISTIC_PREFIX}assistant`, role: 'assistant', content: '', status: 'pending' },
  ];
}

/** Shows the user message at once, plus a pending reply ("Searching…"). */
function applyOptimistic(chat: ChatDetail, variables: SendVariables): ChatDetail {
  const { retryOfMessageId } = variables;
  if (!retryOfMessageId) {
    return { ...chat, messages: [...chat.messages, ...optimisticMessages(chat.id, variables.content)] };
  }
  // Retry: the server reuses both messages and resets the failed reply to pending.
  const userIndex = chat.messages.findIndex((m) => m.id === retryOfMessageId);
  return {
    ...chat,
    messages: chat.messages.map((m, i) =>
      i === userIndex + 1 && m.role === 'assistant'
        ? { ...m, status: 'pending', error_code: null, content: '' }
        : m,
    ),
  };
}

/** Replaces the optimistic messages with the saved ones (same ids on retry). */
function applyResponse(chat: ChatDetail, response: SendMessageResponse): ChatDetail {
  const saved = [response.user_message, response.assistant_message];
  const messages = chat.messages.filter((m) => !m.id.startsWith(OPTIMISTIC_PREFIX));
  for (const message of saved) {
    const index = messages.findIndex((m) => m.id === message.id);
    if (index === -1) messages.push(message);
    else messages[index] = message;
  }
  return { ...chat, messages };
}

export function useSendMessage(chatId: string) {
  const queryClient = useQueryClient();
  const key = chatKey(chatId);

  return useMutation<SendMessageResponse, Error, SendVariables, SendContext>({
    mutationKey: ['sendMessage', chatId],
    mutationFn: ({ content, retryOfMessageId }) =>
      sendMessage(chatId, { content, retry_of_message_id: retryOfMessageId ?? null }),
    onMutate: async (variables) => {
      // A background refetch must not overwrite the optimistic messages.
      await queryClient.cancelQueries({ queryKey: key });
      const previous = queryClient.getQueryData<ChatDetail>(key);
      if (previous) queryClient.setQueryData<ChatDetail>(key, applyOptimistic(previous, variables));
      return { previous };
    },
    onSuccess: (response) => {
      const current = queryClient.getQueryData<ChatDetail>(key);
      if (current) queryClient.setQueryData<ChatDetail>(key, applyResponse(current, response));
      else void queryClient.invalidateQueries({ queryKey: key });
      void queryClient.invalidateQueries({ queryKey: chatsKey });
    },
    onError: (_error, _variables, context) => {
      // Drop the optimistic messages, then load what the server saved (usually the failed reply).
      if (context?.previous) queryClient.setQueryData<ChatDetail>(key, context.previous);
      void queryClient.invalidateQueries({ queryKey: key });
      void queryClient.invalidateQueries({ queryKey: chatsKey });
    },
  });
}
