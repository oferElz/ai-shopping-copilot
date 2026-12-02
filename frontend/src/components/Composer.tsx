// The message box: Enter sends, Shift+Enter adds a line, length-limited.
import type { FormEvent, KeyboardEvent } from 'react';

export const MAX_MESSAGE_LENGTH = 2000;

interface Props {
  value: string;
  onChange: (value: string) => void;
  /** Called with the trimmed text. */
  onSubmit: (text: string) => void;
  disabled?: boolean;
  placeholder?: string;
}

export function Composer({ value, onChange, onSubmit, disabled = false, placeholder }: Props) {
  const text = value.trim();
  const canSend = !disabled && text.length > 0;

  function submit() {
    if (canSend) onSubmit(text);
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    submit();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends; Shift+Enter adds a line; Enter while composing (IME) is left alone.
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  }

  return (
    <form onSubmit={handleSubmit} className="flex items-end gap-2 border-t border-slate-200 bg-white p-3">
      <textarea
        data-testid="composer-input"
        aria-label="Message"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
        disabled={disabled}
        maxLength={MAX_MESSAGE_LENGTH}
        rows={2}
        placeholder={placeholder ?? 'Describe what you are looking for…'}
        className="min-h-11 flex-1 resize-none rounded-xl border border-slate-300 px-3 py-2 focus:border-slate-500 focus:outline-none disabled:bg-slate-50 disabled:text-slate-500"
      />
      <button
        type="submit"
        data-testid="composer-send"
        disabled={!canSend}
        className="h-11 rounded-xl bg-slate-900 px-4 font-medium text-white hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
      >
        {disabled ? 'Sending…' : 'Send'}
      </button>
    </form>
  );
}
