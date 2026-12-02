// In-memory stand-in for the backend, used by the MSW handlers. It follows the backend's send
// rules closely enough for the UI: title rename, retry rules, and a failed
// reply that is saved before the error goes back to the client.
import type {
  ChatDetail,
  ChatListResponse,
  ChatSummary,
  ErrorCode,
  MessageOut,
  ProductCard,
  ProductGroup,
  SearchFilters,
  SendMessageRequest,
  SendMessageResponse,
  StorageNotice,
} from '../api/client.ts';
import { mockProducts } from './products.ts';

export class MockApiError extends Error {
  readonly status: number;
  readonly code: ErrorCode;
  constructor(status: number, code: ErrorCode, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const FAILURE_STATUS: Partial<Record<ErrorCode, number>> = {
  rate_limited: 429,
  llm_unavailable: 503,
  catalog_unavailable: 503,
};

const FAILURE_MESSAGE: Partial<Record<ErrorCode, string>> = {
  rate_limited: 'The assistant is busy right now. Please try again in a minute.',
  llm_unavailable: 'The assistant is unavailable right now.',
  catalog_unavailable: 'The product catalog is unavailable right now.',
};

const STOP_WORDS = new Set(['and', 'the', 'for', 'with', 'show', 'some', 'something', 'want', 'need', 'find', 'under', 'cheap', 'cheapest', 'please']);

let chats = new Map<string, ChatDetail>();
let storageNotice: StorageNotice | null = null;
let nextFailure: ErrorCode | null = null;
let clock = Date.parse('2026-11-30T09:00:00Z');
/** Every send body the handlers received, oldest first (tests check retry ids). */
export const sentBodies: SendMessageRequest[] = [];

function now(): string {
  clock += 1000;
  return new Date(clock).toISOString();
}

function summary(chat: ChatDetail): ChatSummary {
  return { id: chat.id, title: chat.title, created_at: chat.created_at, updated_at: chat.updated_at };
}

function clone<T>(value: T): T {
  return structuredClone(value);
}

function makeTitle(text: string): string {
  if (text.length <= 60) return text;
  const cut = text.slice(0, 60);
  const space = cut.lastIndexOf(' ');
  return `${(space > 0 ? cut.slice(0, space) : cut).trimEnd()}…`;
}

/** The most a group holds (the backend's `SEARCH_RESULT_LIMIT`). */
const GROUP_LIMIT = 30;
const MAX_GROUPS = 4;
const CATEGORIES = [...new Set(mockProducts.map((p) => p.category))];

function words(text: string): string[] {
  return text
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((w) => w.length >= 3 && !STOP_WORDS.has(w));
}

/** Reads one request the way the model would fill `search_products`, roughly. */
function toFilters(request: string): SearchFilters {
  let text = request.toLowerCase();
  let maxPrice: number | null = null;
  const price = /under \$?(\d+(?:\.\d+)?)/.exec(text);
  if (price) {
    maxPrice = Number(price[1]);
    text = text.replace(price[0], ' ');
  }
  const category = CATEGORIES.find((slug) => text.includes(slug.replace(/-/g, ' '))) ?? null;
  if (category) text = text.replace(category.replace(/-/g, ' '), ' ');
  const sortBy: SearchFilters['sort_by'] = /\bcheap(est)?\b/.test(text) ? 'price_asc' : 'relevance';
  const rest = words(text).join(' ').slice(0, 40);
  let keywords = rest ? [rest] : [];
  // Like the real tool, a search needs keywords, a category or a sort: fall back to the raw text.
  if (keywords.length === 0 && !category && sortBy === 'relevance') keywords = [request.trim().slice(0, 40)];
  return { keywords, category, max_price: maxPrice, min_rating: null, sort_by: sortBy };
}

/** Same idea as the backend FakeCatalog: a keyword matches when one of its words appears. */
function search(filters: SearchFilters): ProductCard[] {
  const keywordWords = filters.keywords.flatMap(words);
  const found = mockProducts.filter((p) => {
    if (filters.category && p.category !== filters.category) return false;
    if (filters.max_price !== null && p.price > filters.max_price) return false;
    if (keywordWords.length === 0) return true;
    const haystack = [p.title, p.description, p.category, p.brand ?? '', ...p.tags].join(' ').toLowerCase();
    return keywordWords.some((w) => haystack.includes(w));
  });
  if (filters.sort_by === 'price_asc') found.sort((a, b) => a.price - b.price);
  return found.slice(0, GROUP_LIMIT);
}

/**
 * The mock "agent": text only for flights. Otherwise one group per request ("x and y" is two
 * requests), each with the filters of its search. A request with no match keeps its empty group.
 * Like the backend's RuleBasedFakeLlm, "alternatives" adds a related group per request
 * ("Similar to <request>", the same search without its limits), shown after the matches.
 */
function reply(text: string): { content: string; groups: ProductGroup[] } {
  if (text.toLowerCase().includes('flight')) {
    return {
      content: "I can only help with products from our catalog, and flights aren't in it. Is there something to buy for your trip?",
      groups: [],
    };
  }
  const wantsRelated = /\balternatives\b/i.test(text);
  const requests = text
    .replace(/\s*\balternatives\b/gi, '')
    .split(/\s+and\s+|[,;]/i)
    .map((part) => part.trim())
    .filter(Boolean)
    .slice(0, MAX_GROUPS);
  const groups: ProductGroup[] = requests.map((label) => {
    const filters = toFilters(label);
    const request_limits = { max_price: filters.max_price, min_rating: filters.min_rating };
    return { label, filters, products: search(filters), kind: 'match' as const, request_limits };
  });
  if (wantsRelated) {
    for (const match of [...groups]) {
      const filters = { ...match.filters, max_price: null, min_rating: null };
      const products = search(filters);
      if (products.length > 0) {
        groups.push({ ...match, label: `Similar to ${match.label}`, filters, products, kind: 'related' });
      }
    }
  }
  const content = groups.some((g) => g.products.length > 0)
    ? `Here is what I found for "${text}".`
    : `I found no products for "${text}". Try a broader keyword.`;
  return { content, groups };
}

function message(chatId: string, role: MessageOut['role'], content: string, status: MessageOut['status']): MessageOut {
  return { id: crypto.randomUUID(), chat_id: chatId, role, content, status, groups: [], error_code: null, created_at: now() };
}

function getOrThrow(chatId: string): ChatDetail {
  const chat = chats.get(chatId);
  if (!chat) throw new MockApiError(404, 'chat_not_found', 'This chat no longer exists.');
  return chat;
}

export const mockDb = {
  reset(): void {
    chats = new Map();
    storageNotice = null;
    nextFailure = null;
    clock = Date.parse('2026-11-30T09:00:00Z');
    sentBodies.length = 0;
  },

  /** Stores a chat as if the server had saved it earlier. */
  seedChat(chat: ChatDetail): void {
    chats.set(chat.id, clone(chat));
  },

  setStorageNotice(notice: StorageNotice | null): void {
    storageNotice = notice;
  },

  /** The next send fails with this code; the failed reply is saved, as the server does. */
  failNextReply(code: ErrorCode): void {
    nextFailure = code;
  },

  listChats(): ChatListResponse {
    const list = [...chats.values()]
      .map(summary)
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    return { chats: list, storage_notice: storageNotice };
  },

  createChat(): ChatSummary {
    const at = now();
    const chat: ChatDetail = { id: crypto.randomUUID(), title: 'New chat', created_at: at, updated_at: at, messages: [] };
    chats.set(chat.id, chat);
    return summary(chat);
  },

  getChat(chatId: string): ChatDetail {
    return clone(getOrThrow(chatId));
  },

  sendMessage(chatId: string, body: SendMessageRequest): SendMessageResponse {
    sentBodies.push(clone(body));
    const chat = getOrThrow(chatId);
    const content = body.content.trim();
    if (!content || content.length > 2000) {
      throw new MockApiError(422, 'validation_error', 'Message must be 1–2000 characters.');
    }

    let userMessage: MessageOut;
    let assistant: MessageOut;
    if (body.retry_of_message_id) {
      const lastUserIndex = chat.messages.findLastIndex((m) => m.role === 'user');
      const user = chat.messages[lastUserIndex];
      const next = chat.messages[lastUserIndex + 1];
      if (!user || user.id !== body.retry_of_message_id || user.content !== content || next?.role !== 'assistant' || next.status !== 'failed') {
        throw new MockApiError(422, 'validation_error', 'Only the last failed reply can be retried.');
      }
      userMessage = user;
      assistant = next;
      assistant.status = 'pending';
      assistant.error_code = null;
    } else {
      userMessage = message(chatId, 'user', content, 'completed');
      chat.messages.push(userMessage);
      assistant = message(chatId, 'assistant', '', 'pending');
      chat.messages.push(assistant);
    }
    if (chat.title === 'New chat') chat.title = makeTitle(content);

    const failure = nextFailure;
    nextFailure = null;
    if (failure) {
      assistant.status = 'failed';
      assistant.error_code = failure;
      chat.updated_at = now();
      throw new MockApiError(FAILURE_STATUS[failure] ?? 500, failure, FAILURE_MESSAGE[failure] ?? 'Something went wrong.');
    }

    const result = reply(content);
    assistant.content = result.content;
    assistant.groups = result.groups;
    assistant.status = 'completed';
    chat.updated_at = now();
    return clone({ user_message: userMessage, assistant_message: assistant });
  },
};
