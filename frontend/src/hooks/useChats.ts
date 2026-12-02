// Server state: the chat list and the storage notice.
import { useQuery } from '@tanstack/react-query';
import { listChats } from '../api/client.ts';
import { chatsKey } from '../queryClient.ts';

export function useChats() {
  return useQuery({ queryKey: chatsKey, queryFn: listChats });
}
