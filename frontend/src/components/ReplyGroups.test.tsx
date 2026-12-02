// Tests for the order and headings of match and related groups.
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, test } from 'vitest';
import { makeGroup, product } from '../test/factories.ts';
import { stubTrackLayout } from '../test/layout.ts';
import { RELATED_HEADING, ReplyGroups } from './ReplyGroups.tsx';

const SIX = [101, 100, 107, 104, 111, 78].map(product);
const LAPTOPS = [78, 80, 81].map(product);

function labels(groups: HTMLElement[]): string[] {
  return groups.map((g) => within(g).getAllByRole('heading')[0]?.textContent ?? '');
}

describe('ReplyGroups', () => {
  test('related groups come after the match groups, under one heading, even when listed first', () => {
    render(
      <ReplyGroups
        groupResetKey={0}
        groups={[
          makeGroup('Laptops above $1,000', LAPTOPS, {}, 'related'),
          makeGroup('Laptops under $1,000', []),
          makeGroup('Headphones', [product(101)]),
        ]}
      />,
    );

    const all = screen.getAllByTestId('product-group');
    expect(labels(all)).toEqual(['Laptops under $1,000', 'Headphones', 'Laptops above $1,000']);
    expect(all.map((g) => g.dataset['kind'])).toEqual(['match', 'match', 'related']);

    const related = screen.getByTestId('related-groups');
    expect(within(related).getByRole('heading', { level: 3, name: RELATED_HEADING })).toBeInTheDocument();
    const [relatedGroup] = within(related).getAllByTestId('product-group');
    // The group keeps its own label, one level below the section heading.
    expect(within(relatedGroup!).getByRole('heading', { level: 4, name: 'Laptops above $1,000' })).toBeInTheDocument();
    expect(within(relatedGroup!).getAllByTestId('product-card')).toHaveLength(3);
    // The match groups are not inside the related section.
    expect(within(related).queryByRole('heading', { name: 'Headphones' })).not.toBeInTheDocument();
  });

  test('a reply without related groups has no "Other options" heading', () => {
    render(<ReplyGroups groupResetKey={0} groups={[makeGroup('Headphones', [product(101)])]} />);

    expect(screen.queryByTestId('related-groups')).not.toBeInTheDocument();
    expect(screen.queryByText(RELATED_HEADING)).not.toBeInTheDocument();
  });

  test('a related group behaves like a match group: carousel, arrows and "View all"', async () => {
    stubTrackLayout({ visibleCards: 3 });
    const user = userEvent.setup();
    render(<ReplyGroups groupResetKey={0} groups={[makeGroup('Similar items', SIX, {}, 'related')]} />);

    const group = within(screen.getByTestId('related-groups')).getByTestId('product-group');
    expect(within(group).getByTestId('product-carousel')).toBeInTheDocument();
    expect(within(group).getByTestId('carousel-next')).toBeInTheDocument();

    await user.click(within(group).getByRole('button', { name: 'View all products in Similar items' }));

    expect(within(group).getAllByTestId('product-card')).toHaveLength(6);
    expect(within(group).getByTestId('product-grid')).toBeInTheDocument();
  });

  test('an empty related group still shows its label and "No matches found"', () => {
    render(<ReplyGroups groupResetKey={0} groups={[makeGroup('Similar items', [], {}, 'related')]} />);

    const group = within(screen.getByTestId('related-groups')).getByTestId('product-group');
    expect(within(group).getByTestId('group-no-matches')).toHaveTextContent('No matches found');
  });
});
