// Test data builders for products, groups, messages and chats.
import type { ChatDetail, MessageOut, ProductCard, ProductGroup, SearchFilters } from '../api/client.ts';
import { mockProducts } from '../mocks/products.ts';

export function product(id: number): ProductCard {
  const found = mockProducts.find((p) => p.id === id);
  if (!found) throw new Error(`No mock product ${id}`);
  return found;
}

export function makeFilters(overrides: Partial<SearchFilters> = {}): SearchFilters {
  return { keywords: [], category: null, max_price: null, min_rating: null, sort_by: 'relevance', ...overrides };
}

/** A group as the server sends it: `products` may be empty ("no matches"). */
export function makeGroup(
  label: string,
  products: ProductCard[],
  filters: Partial<SearchFilters> = {},
  kind: ProductGroup['kind'] = 'match',
): ProductGroup {
  return { label, products, filters: makeFilters(filters), kind, request_limits: null };
}

export function makeMessage(overrides: Partial<MessageOut> & Pick<MessageOut, 'id' | 'role'>): MessageOut {
  return {
    chat_id: 'chat-1',
    content: '',
    status: 'completed',
    groups: [],
    error_code: null,
    created_at: '2026-11-29T10:00:00Z',
    ...overrides,
  };
}

export function makeChat(overrides: Partial<ChatDetail> & Pick<ChatDetail, 'id'>): ChatDetail {
  return {
    title: 'New chat',
    created_at: '2026-11-29T10:00:00Z',
    updated_at: '2026-11-29T10:00:00Z',
    messages: [],
    ...overrides,
  };
}
