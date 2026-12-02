// Tests for a product group: carousel, arrows, "View all" and empty groups.
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, test } from 'vitest';
import { makeGroup, product } from '../test/factories.ts';
import { scrollTrackTo, stubTrackLayout } from '../test/layout.ts';
import { ProductGroupView } from './ProductGroupView.tsx';

// Six real fixture products: more than the 3 that fit in the stubbed layout.
const SIX = [101, 100, 107, 104, 111, 78].map(product);
const TWO = [101, 107].map(product);
// The stubbed track: 6 cards of 250 px in a 750 px window, so the end is at 750 px.
const END = 750;

function renderGroup(...args: Parameters<typeof makeGroup>) {
  const user = userEvent.setup();
  render(<ProductGroupView group={makeGroup(...args)} />);
  return { user, group: screen.getByTestId('product-group') };
}

describe('ProductGroupView', () => {
  test('a group renders as a one-row carousel by default', () => {
    const { group } = renderGroup('Apple products', SIX);

    expect(within(group).getByRole('heading', { name: 'Apple products' })).toBeInTheDocument();
    const track = within(group).getByTestId('product-carousel');
    expect(within(track).getAllByTestId('product-card')).toHaveLength(6);
    expect(within(group).queryByTestId('product-grid')).not.toBeInTheDocument();
  });

  test('an arrow shows only when there is more in its direction', () => {
    stubTrackLayout({ visibleCards: 3 });
    const { group } = renderGroup('Apple products', SIX);
    const track = within(group).getByTestId('product-carousel');

    // At the start: only "next".
    expect(within(group).queryByTestId('carousel-prev')).not.toBeInTheDocument();
    expect(within(group).getByTestId('carousel-next')).toHaveAccessibleName('Next products in Apple products');

    // In the middle: both.
    scrollTrackTo(track, 250);
    expect(within(group).getByTestId('carousel-prev')).toHaveAccessibleName('Previous products in Apple products');
    expect(within(group).getByTestId('carousel-next')).toBeInTheDocument();

    // At the end: only "prev".
    scrollTrackTo(track, END);
    expect(within(group).getByTestId('carousel-prev')).toBeInTheDocument();
    expect(within(group).queryByTestId('carousel-next')).not.toBeInTheDocument();
  });

  test('the arrows sit on the card row, not in the header next to "View all"', () => {
    stubTrackLayout({ visibleCards: 3 });
    const { group } = renderGroup('Apple products', SIX);
    scrollTrackTo(within(group).getByTestId('product-carousel'), 250);

    const track = within(group).getByTestId('product-carousel');
    const row = track.parentElement;
    if (!row) throw new Error('track without a parent');
    expect(within(row).getByTestId('carousel-prev')).toBeInTheDocument();
    expect(within(row).getByTestId('carousel-next')).toBeInTheDocument();
    expect(within(row).queryByTestId('group-view-all')).not.toBeInTheDocument();
  });

  test('an arrow click scrolls the track by one visible page', async () => {
    const { clientWidth, scrollBy } = stubTrackLayout({ visibleCards: 3 });
    const { user, group } = renderGroup('Apple products', SIX);
    const track = within(group).getByTestId('product-carousel');

    await user.click(within(group).getByTestId('carousel-next'));
    // No stylesheet in unit tests, so the gap is 0 here (pageStep adds it; see its own test).
    expect(scrollBy).toHaveBeenLastCalledWith({ left: clientWidth });
    expect(scrollBy.mock.contexts.at(-1)).toBe(track);

    scrollTrackTo(track, END);
    await user.click(within(group).getByTestId('carousel-prev'));
    expect(scrollBy).toHaveBeenLastCalledWith({ left: -clientWidth });
  });

  test('the row itself is not focusable: the keyboard reaches only the buttons', async () => {
    stubTrackLayout({ visibleCards: 3 });
    const { user, group } = renderGroup('Apple products', SIX);
    const track = within(group).getByTestId('product-carousel');

    expect(track).not.toHaveAttribute('tabindex');
    expect(track).toHaveAccessibleName('Products in Apple products');
    await user.tab();
    expect(within(group).getByTestId('group-view-all')).toHaveFocus();
    await user.tab();
    expect(within(group).getByTestId('carousel-next')).toHaveFocus();
    await user.tab();
    expect(document.body).toHaveFocus(); // nothing inside the row takes focus
  });

  test('when the focused arrow disappears at the end, focus moves to the other arrow', async () => {
    stubTrackLayout({ visibleCards: 3 });
    const { user, group } = renderGroup('Apple products', SIX);
    const track = within(group).getByTestId('product-carousel');

    await user.tab();
    await user.tab();
    await user.keyboard('{Enter}'); // "next", from the keyboard
    scrollTrackTo(track, END); // the smooth scroll reaches the end

    expect(within(group).queryByTestId('carousel-next')).not.toBeInTheDocument();
    expect(within(group).getByTestId('carousel-prev')).toHaveFocus();

    await user.keyboard('{Enter}');
    scrollTrackTo(track, 0);
    expect(within(group).queryByTestId('carousel-prev')).not.toBeInTheDocument();
    expect(within(group).getByTestId('carousel-next')).toHaveFocus();
  });

  test('"View all" switches this group to a grid in place, with no control back', async () => {
    stubTrackLayout({ visibleCards: 3 });
    const { user, group } = renderGroup('Apple products', SIX);

    await user.click(within(group).getByRole('button', { name: 'View all products in Apple products' }));

    const grid = within(group).getByTestId('product-grid');
    expect(within(grid).getAllByTestId('product-card')).toHaveLength(6);
    expect(within(group).queryByTestId('product-carousel')).not.toBeInTheDocument();
    expect(within(group).queryByRole('button')).not.toBeInTheDocument();
    expect(grid).toHaveFocus();
  });

  test('a group whose cards all fit has no "View all" and no arrows', () => {
    stubTrackLayout({ visibleCards: 3 });
    const { group } = renderGroup('Headphones', TWO);

    expect(within(group).getByTestId('product-carousel')).toBeInTheDocument();
    expect(within(group).queryByTestId('group-view-all')).not.toBeInTheDocument();
    expect(within(group).queryByTestId('carousel-prev')).not.toBeInTheDocument();
    expect(within(group).queryByTestId('carousel-next')).not.toBeInTheDocument();
  });

  test('an empty group shows its label and "No matches found", and no carousel', () => {
    const { group } = renderGroup('Laptops under $1,000', [], { category: 'laptops', max_price: 1000 });

    expect(within(group).getByRole('heading', { name: 'Laptops under $1,000' })).toBeInTheDocument();
    expect(within(group).getByTestId('group-no-matches')).toHaveTextContent('No matches found');
    expect(within(group).queryByTestId('product-carousel')).not.toBeInTheDocument();
    expect(within(group).queryByTestId('product-card')).not.toBeInTheDocument();
  });

  test('the search filters are not shown to the user', () => {
    stubTrackLayout({ visibleCards: 3 });
    const { group } = renderGroup('Headphones', SIX, {
      keywords: ['headphones', 'earphones'],
      category: 'mobile-accessories',
      max_price: 300,
      min_rating: 4,
      sort_by: 'price_asc',
    });

    expect(within(group).queryByRole('list', { name: 'Search filters' })).not.toBeInTheDocument();
    expect(group).not.toHaveTextContent(/≤ \$300|★ 4\+|Lowest price first|“headphones”/);
  });

  test('the user never sees result counts', () => {
    stubTrackLayout({ visibleCards: 3 });
    const { group } = renderGroup('Apple products', SIX);
    expect(group).not.toHaveTextContent(/\b\d+\s+(of|products|results|items)\b/i);
  });
});
