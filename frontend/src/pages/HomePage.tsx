// `/`: no chat open yet; the first message creates a chat.
import { useState } from 'react';
import { useLocation } from 'react-router';
import { errorText } from '../api/errorText.ts';
import { Composer } from '../components/Composer.tsx';
import { ErrorBanner } from '../components/ErrorBanner.tsx';
import { useCreateChat } from '../hooks/useCreateChat.ts';
import { readNotice } from '../routeState.ts';

const EXAMPLES = ['Wireless headphones under $200', 'Running shoes and a water bottle', 'Something cheap and cool'];

/** `/`: no chat open. Sending a message creates a chat, then opens it. */
export function HomePage() {
  const location = useLocation();
  const createChat = useCreateChat();
  const [draft, setDraft] = useState('');
  const [noticeDismissed, setNoticeDismissed] = useState(false);
  const notice = readNotice(location.state);

  function submit(text: string) {
    setDraft('');
    createChat.mutate(
      { initialMessage: text },
      { onError: () => setDraft((current) => current || text) },
    );
  }

  return (
    <main className="flex min-h-0 flex-1 flex-col">
      {notice && !noticeDismissed && (
        <ErrorBanner message={notice} onDismiss={() => setNoticeDismissed(true)} />
      )}
      {createChat.error && (
        <ErrorBanner message={errorText(createChat.error)} onDismiss={() => createChat.reset()} />
      )}
      <div className="relative flex min-h-0 flex-1 flex-col items-center justify-center gap-4 overflow-y-auto p-6 text-center">
        <h1 className="text-2xl font-semibold">What are you shopping for?</h1>
        <p className="max-w-md text-slate-600">
          Describe what you need and I will find matching products from the catalog.
        </p>
        <ul className="flex flex-wrap justify-center gap-2">
          {EXAMPLES.map((example) => (
            <li key={example}>
              <button
                type="button"
                onClick={() => setDraft(example)}
                className="rounded-full border border-slate-300 bg-white px-3 py-1 text-sm text-slate-700 hover:bg-slate-100"
              >
                {example}
              </button>
            </li>
          ))}
        </ul>
      </div>
      <Composer value={draft} onChange={setDraft} onSubmit={submit} disabled={createChat.isPending} />
    </main>
  );
}
