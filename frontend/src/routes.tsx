// Route table: `/` (new chat) and `/chat/:chatId`, inside the app layout.
import { Navigate, type RouteObject } from 'react-router';
import { AppLayout } from './pages/AppLayout.tsx';
import { ChatRoute } from './pages/ChatPage.tsx';
import { HomePage } from './pages/HomePage.tsx';

/** Shared by the browser router (App) and the memory router in tests. */
export const routes: RouteObject[] = [
  {
    path: '/',
    element: <AppLayout />,
    children: [
      { index: true, element: <HomePage /> },
      { path: 'chat/:chatId', element: <ChatRoute /> },
      { path: '*', element: <Navigate to="/" replace /> },
    ],
  },
];
