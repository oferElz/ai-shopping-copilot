// Tests for the message box.
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, test, vi } from 'vitest';
import { Composer } from './Composer.tsx';

function Harness({ onSubmit, disabled = false }: { onSubmit: (text: string) => void; disabled?: boolean }) {
  const [value, setValue] = useState('');
  return <Composer value={value} onChange={setValue} onSubmit={onSubmit} disabled={disabled} />;
}

describe('Composer', () => {
  test('Enter sends the trimmed text; Shift+Enter adds a new line', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    const input = screen.getByTestId('composer-input');

    await user.type(input, '  red shoes{Shift>}{Enter}{/Shift}size 42');
    expect(input).toHaveValue('  red shoes\nsize 42');
    expect(onSubmit).not.toHaveBeenCalled();

    await user.keyboard('{Enter}');
    expect(onSubmit).toHaveBeenCalledWith('red shoes\nsize 42');
  });

  test('does not send blank text', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);

    await user.type(screen.getByTestId('composer-input'), '   {Enter}');
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByTestId('composer-send')).toBeDisabled();
  });

  test('is disabled while sending', () => {
    render(<Harness onSubmit={vi.fn()} disabled />);
    expect(screen.getByTestId('composer-input')).toBeDisabled();
    expect(screen.getByTestId('composer-send')).toBeDisabled();
  });
});
