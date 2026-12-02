// Tests for an open chat: sending, cards, errors, retry and refresh.
import { screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, test } from 'vitest';
import { mockDb, sentBodies } from '../mocks/db.ts';
import { server } from '../mocks/server.ts';
import { makeChat, makeGroup, makeMessage, product } from '../test/factories.ts';
import { stubTrackLayout } from '../test/layout.ts';
import { renderApp } from '../test/renderApp.tsx';

const CHAT_ID = 'chat-1';

/** Holds every send request until `release()` is called, then lets the normal handler answer. */
function holdSends() {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  server.use(
    http.post('*/api/chats/:chatId/messages', async () => {
      await gate;
      return undefined; // fall through to the default handler
    }),
  );
  return release;
}

describe('ChatPage', () => {
  test('sending shows the user text at once, then the reply with groups and cards', async () => {
    mockDb.seedChat(makeChat({ id: CHAT_ID }));
    const release = holdSends();
    const { user } = renderApp(`/chat/${CHAT_ID}`);

    const input = await screen.findByTestId('composer-input');
    await waitFor(() => expect(input).toBeEnabled());
    await user.type(input, 'apple airpods{Enter}');

    // Before the server answers: optimistic user message and the placeholder.
    expect(screen.getByTestId('message-user')).toHaveTextContent('apple airpods');
    expect(screen.getByTestId('message-assistant')).toHaveTextContent('Searching…');
    expect(input).toBeDisabled();
    expect(input).toHaveValue('');

    release();

    const group = await screen.findByTestId('product-group');
    expect(within(group).getByText('apple airpods')).toBeInTheDocument();
    const titles = within(group).getAllByTestId('product-title').map((t) => t.textContent);
    expect(titles).toContain('Apple AirPods Max Silver');
    expect(screen.queryByText('Searching…')).not.toBeInTheDocument();
    expect(screen.getAllByTestId('message-user')).toHaveLength(1);
    expect(screen.getAllByTestId('message-assistant')).toHaveLength(1);
    expect(sentBodies).toEqual([{ content: 'apple airpods', retry_of_message_id: null }]);
  });

  test('429: shows the busy banner, keeps the draft, and retry resends with retry_of_message_id', async () => {
    mockDb.seedChat(makeChat({ id: CHAT_ID }));
    mockDb.failNextReply('rate_limited');
    const { user } = renderApp(`/chat/${CHAT_ID}`);

    const input = await screen.findByTestId('composer-input');
    await waitFor(() => expect(input).toBeEnabled());
    await user.type(input, 'wireless earphones{Enter}');

    const banner = await screen.findByTestId('error-banner');
    expect(banner).toHaveTextContent(/busy.*try again in a minute/i);
    expect(input).toHaveValue('wireless earphones');

    // The refetched chat shows the failed reply the server saved, with a retry button.
    const retry = await screen.findByTestId('message-retry');
    expect(screen.getByTestId('message-assistant')).toHaveTextContent(/busy/i);

    await user.click(retry);

    const userMessageId = mockDb.getChat(CHAT_ID).messages[0]?.id;
    expect(sentBodies.at(-1)).toEqual({ content: 'wireless earphones', retry_of_message_id: userMessageId });
    expect(await screen.findAllByTestId('product-card')).not.toHaveLength(0);
    expect(screen.queryByTestId('error-banner')).not.toBeInTheDocument();
    expect(screen.queryByTestId('message-retry')).not.toBeInTheDocument();
    expect(screen.getAllByTestId('message-user')).toHaveLength(1);
  });

  test('a text-only reply ("flight") renders no cards', async () => {
    mockDb.seedChat(makeChat({ id: CHAT_ID }));
    const { user } = renderApp(`/chat/${CHAT_ID}`);

    const input = await screen.findByTestId('composer-input');
    await waitFor(() => expect(input).toBeEnabled());
    await user.type(input, 'a flight to Tokyo{Enter}');

    expect(await screen.findByText(/flights aren't in it/)).toBeInTheDocument();
    expect(screen.queryByTestId('product-group')).not.toBeInTheDocument();
    expect(screen.queryByTestId('product-card')).not.toBeInTheDocument();
  });

  test('refresh: a fresh render of /chat/:id loads messages and cards from the server', async () => {
    mockDb.seedChat(
      makeChat({
        id: CHAT_ID,
        title: 'Headphones',
        messages: [
          makeMessage({ id: 'm1', role: 'user', content: 'headphones please' }),
          makeMessage({
            id: 'm2',
            role: 'assistant',
            content: 'Here are some headphones.',
            groups: [makeGroup('Headphones', [product(101), product(107)])],
          }),
        ],
      }),
    );
    const first = renderApp(`/chat/${CHAT_ID}`);
    expect(await screen.findAllByTestId('product-card')).toHaveLength(2);
    first.unmount();

    renderApp(`/chat/${CHAT_ID}`);
    expect(await screen.findByRole('heading', { level: 1, name: 'Headphones' })).toBeInTheDocument();
    expect(screen.getByTestId('message-user')).toHaveTextContent('headphones please');
    expect(screen.getByTestId('message-assistant')).toHaveTextContent('Here are some headphones.');
    const titles = screen.getAllByTestId('product-title').map((t) => t.textContent);
    expect(titles).toEqual(['Apple AirPods Max Silver', 'Beats Flex Wireless Earphones']);
  });

  test('a failed reply saved earlier still offers a retry after a refresh', async () => {
    mockDb.seedChat(
      makeChat({
        id: CHAT_ID,
        messages: [
          makeMessage({ id: 'm1', role: 'user', content: 'apple' }),
          makeMessage({ id: 'm2', role: 'assistant', status: 'failed', error_code: 'interrupted' }),
        ],
      }),
    );
    const { user } = renderApp(`/chat/${CHAT_ID}`);

    await user.click(await screen.findByTestId('message-retry'));

    expect(sentBodies.at(-1)).toEqual({ content: 'apple', retry_of_message_id: 'm1' });
    expect(await screen.findAllByTestId('product-card')).not.toHaveLength(0);
  });

  test('an unknown chat id redirects to / with a notice', async () => {
    const { router } = renderApp('/chat/does-not-exist');

    expect(await screen.findByTestId('error-banner')).toHaveTextContent('This chat no longer exists');
    expect(router.state.location.pathname).toBe('/');
  });

  test('a not_found error (unknown route) is not a missing chat: no redirect', async () => {
    server.use(
      http.get('*/api/chats/:chatId', () =>
        HttpResponse.json({ code: 'not_found', message: 'Not found.' }, { status: 404 }),
      ),
    );
    const { router } = renderApp(`/chat/${CHAT_ID}`);

    expect(await screen.findByTestId('error-banner')).toHaveTextContent(/not available/);
    expect(router.state.location.pathname).toBe(`/chat/${CHAT_ID}`);
  });
});

describe('ChatPage: group views reset to the carousel', () => {
  // Six products: more than the 3 cards that fit in the stubbed layout, so "View all" shows.
  const SIX = [101, 100, 107, 104, 111, 78].map(product);

  function seedChatWithGroup(id: string, title: string) {
    mockDb.seedChat(
      makeChat({
        id,
        title,
        messages: [
          makeMessage({ id: `${id}-u`, chat_id: id, role: 'user', content: 'apple things' }),
          makeMessage({
            id: `${id}-a`,
            chat_id: id,
            role: 'assistant',
            content: 'Here you go.',
            groups: [makeGroup('Apple things', SIX, { keywords: ['apple'] })],
          }),
        ],
      }),
    );
  }

  async function openFirstGroupGrid(user: ReturnType<typeof renderApp>['user']) {
    const [group] = await screen.findAllByTestId('product-group');
    if (!group) throw new Error('no group');
    await user.click(within(group).getByTestId('group-view-all'));
    expect(within(group).getByTestId('product-grid')).toBeInTheDocument();
  }

  function expectFirstGroupIsCarousel() {
    const [group] = screen.getAllByTestId('product-group');
    if (!group) throw new Error('no group');
    expect(within(group).getByTestId('product-carousel')).toBeInTheDocument();
    expect(within(group).queryByTestId('product-grid')).not.toBeInTheDocument();
  }

  test('sending a new message turns every earlier grid back into a carousel', async () => {
    stubTrackLayout({ visibleCards: 3 });
    seedChatWithGroup(CHAT_ID, 'Apple chat');
    const release = holdSends();
    const { user } = renderApp(`/chat/${CHAT_ID}`);
    await openFirstGroupGrid(user);

    await user.type(screen.getByTestId('composer-input'), 'kiwi{Enter}');

    // At once, on send: the earlier group is a carousel again.
    expectFirstGroupIsCarousel();

    // And it stays one when the reply (with its own group) arrives.
    release();
    await waitFor(() => expect(screen.getAllByTestId('product-group')).toHaveLength(2));
    expectFirstGroupIsCarousel();
  });

  test('the grid stays while the chat re-renders without a new message', async () => {
    stubTrackLayout({ visibleCards: 3 });
    seedChatWithGroup(CHAT_ID, 'Apple chat');
    const { user, queryClient } = renderApp(`/chat/${CHAT_ID}`);
    await openFirstGroupGrid(user);

    await queryClient.refetchQueries({ queryKey: ['chat', CHAT_ID] });

    expect(screen.getByTestId('product-grid')).toBeInTheDocument();
  });

  test('reopening the chat (switch away and back) shows the carousel again', async () => {
    stubTrackLayout({ visibleCards: 3 });
    seedChatWithGroup(CHAT_ID, 'Apple chat');
    mockDb.seedChat(makeChat({ id: 'chat-2', title: 'Other chat' }));
    const { user } = renderApp(`/chat/${CHAT_ID}`);
    await openFirstGroupGrid(user);

    await user.click(await screen.findByRole('link', { name: 'Other chat' }));
    await screen.findByRole('heading', { level: 1, name: 'Other chat' });
    await user.click(screen.getByRole('link', { name: 'Apple chat' }));

    await screen.findByRole('heading', { level: 1, name: 'Apple chat' });
    expectFirstGroupIsCarousel();
  });

  test('a refresh shows the carousel again', async () => {
    stubTrackLayout({ visibleCards: 3 });
    seedChatWithGroup(CHAT_ID, 'Apple chat');
    const first = renderApp(`/chat/${CHAT_ID}`);
    await openFirstGroupGrid(first.user);
    first.unmount();

    renderApp(`/chat/${CHAT_ID}`);

    await screen.findByTestId('product-group');
    expectFirstGroupIsCarousel();
  });

  test('a reply with an empty group shows "No matches found" next to the found group', async () => {
    mockDb.seedChat(makeChat({ id: CHAT_ID }));
    const { user } = renderApp(`/chat/${CHAT_ID}`);
    const input = await screen.findByTestId('composer-input');
    await waitFor(() => expect(input).toBeEnabled());

    await user.type(input, 'kiwi and laptops under $1000{Enter}');

    const groups = await screen.findAllByTestId('product-group');
    expect(groups).toHaveLength(2);
    const [kiwi, laptops] = groups as [HTMLElement, HTMLElement];
    expect(within(kiwi).getAllByTestId('product-title').map((t) => t.textContent)).toEqual(['Kiwi']);
    expect(within(laptops).getByTestId('group-no-matches')).toHaveTextContent('No matches found');
    expect(within(laptops).getByRole('heading')).toHaveTextContent(/laptops/i);
  });

  test('related options appear after the matches under "Other options you might consider"', async () => {
    mockDb.seedChat(makeChat({ id: CHAT_ID }));
    const { user } = renderApp(`/chat/${CHAT_ID}`);
    const input = await screen.findByTestId('composer-input');
    await waitFor(() => expect(input).toBeEnabled());

    await user.type(input, 'laptops under $1000 alternatives{Enter}');

    const related = await screen.findByTestId('related-groups');
    const reply = screen.getAllByTestId('message-assistant').at(-1)!;
    const [match, other] = within(reply).getAllByTestId('product-group') as [HTMLElement, HTMLElement];
    expect(match.dataset['kind']).toBe('match');
    expect(within(match).getByTestId('group-no-matches')).toHaveTextContent('No matches found');
    expect(within(related).getByRole('heading', { name: 'Other options you might consider' })).toBeInTheDocument();
    expect(related).toContainElement(other);
    expect(within(other).getByRole('heading', { name: 'Similar to laptops under $1000' })).toBeInTheDocument();
    const prices = within(other).getAllByTestId('product-price').map((p) => p.textContent);
    expect(prices).toHaveLength(3);
    // The related section comes after the match group in the document.
    expect(match.compareDocumentPosition(related) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
