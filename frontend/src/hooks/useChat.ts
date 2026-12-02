// Server state: one chat with its messages.
import { useQuery } from '@tanstack/react-query';
import { getChat } from '../api/client.ts';
import { chatKey } from '../queryClient.ts';

export function useChat(chatId: string) {
  return useQuery({ queryKey: chatKey(chatId), queryFn: () => getChat(chatId) });
}
