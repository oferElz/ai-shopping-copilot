// Renders the whole app at a path, with a fresh query client and a memory router.
import { QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { createQueryClient } from '../queryClient.ts';
import { routes } from '../routes.tsx';

/**
 * Renders the real app at `path` with a fresh query cache, like a page load.
 * Calling it again with the same path simulates a browser refresh: only MSW keeps state.
 */
export function renderApp(path = '/') {
  const queryClient = createQueryClient({ retry: false });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const user = userEvent.setup();
  const view = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...view, router, user, queryClient };
}
