// Tests for starting a chat from the home page.
import { screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, test } from 'vitest';
import { mockDb, sentBodies } from '../mocks/db.ts';
import { server } from '../mocks/server.ts';
import { renderApp } from '../test/renderApp.tsx';

describe('HomePage', () => {
  test('sending from / creates a chat, opens it, and shows the reply with cards', async () => {
    const { user, router } = renderApp('/');

    await user.type(screen.getByTestId('composer-input'), 'running shoes{Enter}');

    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/chat\/.+/));
    expect(await screen.findByTestId('message-user')).toHaveTextContent('running shoes');
    expect(await screen.findAllByTestId('product-card')).not.toHaveLength(0);
    expect(sentBodies).toHaveLength(1);

    // The chat was renamed from its first message, and the sidebar shows it.
    const chatId = router.state.location.pathname.replace('/chat/', '');
    expect(mockDb.getChat(chatId).title).toBe('running shoes');
    expect(await screen.findByRole('link', { name: 'running shoes' })).toHaveAttribute('aria-current', 'page');
  });

  test('if the chat cannot be created, the error shows and the draft is kept', async () => {
    server.use(
      http.post('*/api/chats', () =>
        HttpResponse.json({ code: 'storage_full', message: 'Storage is full.' }, { status: 507 }),
      ),
    );
    const { user, router } = renderApp('/');

    await user.type(screen.getByTestId('composer-input'), 'kiwi{Enter}');

    expect(await screen.findByTestId('error-banner')).toHaveTextContent(/storage is full/i);
    expect(screen.getByTestId('composer-input')).toHaveValue('kiwi');
    expect(router.state.location.pathname).toBe('/');
  });
});
