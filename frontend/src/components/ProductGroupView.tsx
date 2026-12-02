// One product group: its label, then a carousel, a "View all" grid or "No matches found".
import { useId, useState } from 'react';
import type { ProductCard as ProductCardData, ProductGroup } from '../api/client.ts';
import { ProductCard } from './ProductCard.tsx';
import { ProductCarousel } from './ProductCarousel.tsx';

/** Focuses the grid when "View all" opens it: the button that had focus is gone. */
function focusOnMount(element: HTMLElement | null): void {
  element?.focus({ preventScroll: true });
}

function ProductGrid({ products, label }: { products: ProductCardData[]; label: string }) {
  // Grid rows stretch their cells to the tallest card, so each row has equal-height cards.
  return (
    <ul
      ref={focusOnMount}
      data-testid="product-grid"
      aria-label={`All products in ${label}`}
      tabIndex={-1}
      className="grid grid-cols-1 gap-3 focus:outline-none sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4"
    >
      {products.map((product) => (
        <li key={product.id} className="flex">
          <ProductCard product={product} />
        </li>
      ))}
    </ul>
  );
}

/**
 * One group = one search: the label, then "No matches found" (empty group), the carousel
 * (default) or the grid (after "View all"). There is no way back to the
 * carousel from here: the parent resets the view by remounting the group (a new `key`) when
 * the user sends a message, and a refresh or reopening the chat mounts it fresh.
 */
export function ProductGroupView({ group, headingLevel = 3 }: { group: ProductGroup; headingLevel?: 3 | 4 }) {
  const headingId = useId();
  const [showAll, setShowAll] = useState(false);

  // A related group sits under the "Other options" heading (h3), so its label is an h4.
  const Heading = headingLevel === 4 ? 'h4' : 'h3';
  const header = (
    <Heading id={headingId} className="min-w-0 text-sm font-medium text-slate-700">
      {group.label}
    </Heading>
  );

  let body;
  if (group.products.length === 0) {
    body = (
      <>
        {header}
        <p data-testid="group-no-matches" className="mt-2 text-sm text-slate-500">
          No matches found
        </p>
      </>
    );
  } else if (showAll) {
    body = (
      <>
        <div className="mb-2">{header}</div>
        <ProductGrid products={group.products} label={group.label} />
      </>
    );
  } else {
    body = (
      <ProductCarousel
        products={group.products}
        label={group.label}
        header={header}
        onViewAll={() => setShowAll(true)}
      />
    );
  }

  return (
    <section data-testid="product-group" data-kind={group.kind} aria-labelledby={headingId} className="mt-3">
      {body}
    </section>
  );
}
