// Tests for the chat list: order, opening a chat, and "New chat".
import { screen, waitFor } from '@testing-library/react';
import { describe, expect, test } from 'vitest';
import { mockDb } from '../mocks/db.ts';
import { makeChat, makeMessage } from '../test/factories.ts';
import { renderApp } from '../test/renderApp.tsx';

function seedThreeChats() {
  mockDb.seedChat(makeChat({ id: 'old', title: 'Old chat', updated_at: '2026-11-20T10:00:00Z' }));
  mockDb.seedChat(
    makeChat({
      id: 'newest',
      title: 'Newest chat',
      updated_at: '2026-11-29T10:00:00Z',
      messages: [makeMessage({ id: 'n1', chat_id: 'newest', role: 'user', content: 'newest question' })],
    }),
  );
  mockDb.seedChat(
    makeChat({
      id: 'middle',
      title: 'Middle chat',
      updated_at: '2026-11-25T10:00:00Z',
      messages: [makeMessage({ id: 'x1', chat_id: 'middle', role: 'user', content: 'middle question' })],
    }),
  );
}

describe('Sidebar chat list', () => {
  test('lists chats newest first', async () => {
    seedThreeChats();
    renderApp('/');

    await waitFor(() => expect(screen.getAllByTestId('chat-list-item')).toHaveLength(3));
    const titles = screen.getAllByTestId('chat-list-item').map((item) => item.textContent);
    expect(titles).toEqual(['Newest chat', 'Middle chat', 'Old chat']);
  });

  test('clicking an item opens that chat and highlights it', async () => {
    seedThreeChats();
    const { user, router } = renderApp('/');

    await user.click(await screen.findByRole('link', { name: 'Middle chat' }));

    expect(router.state.location.pathname).toBe('/chat/middle');
    expect(await screen.findByTestId('message-user')).toHaveTextContent('middle question');
    expect(screen.getByRole('link', { name: 'Middle chat' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('link', { name: 'Newest chat' })).not.toHaveAttribute('aria-current');
  });

  test('"New chat" creates a chat and navigates to it', async () => {
    seedThreeChats();
    const { user, router } = renderApp('/chat/newest');
    await screen.findByText('newest question');

    await user.click(screen.getByTestId('new-chat-button'));

    await waitFor(() => expect(router.state.location.pathname).not.toBe('/chat/newest'));
    const newId = router.state.location.pathname.replace('/chat/', '');
    expect(mockDb.listChats().chats.map((c) => c.id)).toContain(newId);
    // Wait for the end state: the list can show the new chat's link a moment before it settles.
    await waitFor(() =>
      expect(screen.getByRole('link', { name: 'New chat' })).toHaveAttribute('aria-current', 'page'),
    );
    expect(screen.queryByTestId('message-user')).not.toBeInTheDocument();
  });
});
