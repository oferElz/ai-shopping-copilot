// The app shell: the sidebar, the storage notice and the current page.
import { useState } from 'react';
import { Outlet } from 'react-router';
import { Sidebar } from '../components/Sidebar.tsx';
import { StorageNoticeBanner } from '../components/StorageNoticeBanner.tsx';
import { useChats } from '../hooks/useChats.ts';
import { useCreateChat } from '../hooks/useCreateChat.ts';

export function AppLayout() {
  const chats = useChats();
  const createChat = useCreateChat();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // Remember which notice was dismissed, so a later, different notice still shows.
  const [dismissedNotice, setDismissedNotice] = useState<string | null>(null);

  const notice = chats.data?.storage_notice ?? null;
  const showNotice = notice !== null && notice.occurred_at !== dismissedNotice;

  return (
    <div className="flex h-dvh bg-slate-50 text-slate-900">
      <aside
        id="chat-sidebar"
        className={`${sidebarOpen ? 'flex' : 'hidden'} fixed inset-y-0 left-0 z-20 w-72 flex-col border-r border-slate-200 bg-white md:static md:flex`}
      >
        <div className="hidden px-4 pt-4 text-lg font-semibold md:block">AI Shopping Copilot</div>
        <Sidebar
          chats={chats.data?.chats}
          isLoading={chats.isPending}
          error={chats.error}
          creating={createChat.isPending}
          onNewChat={() => {
            setSidebarOpen(false);
            createChat.mutate({});
          }}
          onNavigate={() => setSidebarOpen(false)}
        />
      </aside>
      {sidebarOpen && (
        <div
          aria-hidden="true"
          className="fixed inset-0 z-10 bg-black/30 md:hidden"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-slate-200 bg-white px-3 py-2 md:hidden">
          <button
            type="button"
            aria-label={sidebarOpen ? 'Close chat list' : 'Open chat list'}
            aria-expanded={sidebarOpen}
            aria-controls="chat-sidebar"
            onClick={() => setSidebarOpen((open) => !open)}
            className="rounded-md px-2 py-1 text-xl leading-none hover:bg-slate-100"
          >
            ☰
          </button>
          <span className="font-semibold">AI Shopping Copilot</span>
        </header>
        {showNotice && (
          <StorageNoticeBanner notice={notice} onDismiss={() => setDismissedNotice(notice.occurred_at)} />
        )}
        <Outlet />
      </div>
    </div>
  );
}
