// Creates a chat, seeds the cache and opens it.
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router';
import { createChat, type ChatDetail, type ChatSummary } from '../api/client.ts';
import { chatKey, chatsKey } from '../queryClient.ts';
import type { ChatLocationState } from '../routeState.ts';

export interface CreateChatVariables {
  /** Text typed on `/`: the chat page sends it as soon as it opens. */
  initialMessage?: string;
}

export function useCreateChat() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  // The variables are read in onSuccess only; the request itself has no body.
  return useMutation<ChatSummary, Error, CreateChatVariables>({
    mutationFn: () => createChat(),
    onSuccess: (chat, variables) => {
      // Seed the chat so the page renders at once and the optimistic send has a cache entry.
      const detail: ChatDetail = { ...chat, messages: [] };
      queryClient.setQueryData(chatKey(chat.id), detail);
      void queryClient.invalidateQueries({ queryKey: chatsKey });
      const state: ChatLocationState | undefined = variables.initialMessage
        ? { initialMessage: variables.initialMessage }
        : undefined;
      void navigate(`/chat/${chat.id}`, { state });
    },
  });
}
