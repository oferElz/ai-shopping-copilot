// Tests for the storage notice in the app shell.
import { screen, waitFor } from '@testing-library/react';
import { describe, expect, test } from 'vitest';
import { mockDb } from '../mocks/db.ts';
import { renderApp } from '../test/renderApp.tsx';

describe('storage notice', () => {
  test('is shown when the chat list has one, and can be dismissed', async () => {
    mockDb.setStorageNotice({
      kind: 'recovered_from_corruption',
      message: 'Your chat history was damaged and has been reset.',
      backup_file: 'chat.db.corrupt-20261130T090000',
      occurred_at: '2026-11-30T09:00:00Z',
    });
    const { user } = renderApp('/');

    const notice = await screen.findByTestId('storage-notice');
    expect(notice).toHaveTextContent('Your chat history was damaged and has been reset.');
    expect(notice).toHaveTextContent('chat.db.corrupt-20261130T090000');

    await user.click(screen.getByRole('button', { name: 'Dismiss storage notice' }));
    expect(screen.queryByTestId('storage-notice')).not.toBeInTheDocument();
  });

  test('is absent when there is no notice', async () => {
    renderApp('/');
    await waitFor(() => expect(screen.queryByText('Loading chats…')).not.toBeInTheDocument());
    expect(screen.queryByTestId('storage-notice')).not.toBeInTheDocument();
  });
});
