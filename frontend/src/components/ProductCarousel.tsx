// A one-row carousel of product cards, moved with arrow buttons.
import { useEffect, useRef, type MouseEvent, type ReactNode } from 'react';
import type { ProductCard as ProductCardData } from '../api/client.ts';
import { useCarousel } from '../hooks/useCarousel.ts';
import { ProductCard } from './ProductCard.tsx';

interface Props {
  products: ProductCardData[];
  /** The group label, used in the controls' accessible names. */
  label: string;
  /** The group heading, shown on the left of "View all". */
  header: ReactNode;
  onViewAll: () => void;
}

type Arrow = 'prev' | 'next';

const VIEW_ALL =
  'ml-auto inline-flex h-8 shrink-0 items-center justify-center rounded-full border border-slate-300 bg-white px-3 text-sm font-medium text-slate-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-500';

// Round, dark and semi-transparent, over the edge of the card row and centered on it.
const ARROW =
  'absolute top-1/2 z-10 inline-flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full bg-black/40 text-white shadow-md transition-colors hover:bg-black/60 focus-visible:bg-black/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900';

function Chevron({ direction }: { direction: 'left' | 'right' }) {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true" className="h-5 w-5">
      <path
        fillRule="evenodd"
        clipRule="evenodd"
        d={
          direction === 'left'
            ? 'M12.79 5.23a.75.75 0 0 1-.02 1.06L8.83 10l3.94 3.71a.75.75 0 1 1-1.04 1.08l-4.5-4.25a.75.75 0 0 1 0-1.08l4.5-4.25a.75.75 0 0 1 1.06.02Z'
            : 'M7.21 14.77a.75.75 0 0 1 .02-1.06L11.17 10 7.23 6.29a.75.75 0 1 1 1.04-1.08l4.5 4.25a.75.75 0 0 1 0 1.08l-4.5 4.25a.75.75 0 0 1-1.06-.02Z'
        }
      />
    </svg>
  );
}

/**
 * One row of cards: 1 / 2 / 3 / 4 visible from 0 / 640 / 1024 / 1280 px screen
 * width. The arrows over the row's left and right edges are the only way to move it: the track
 * clips its overflow (no scrollbar, no wheel, touch or keyboard scrolling) and is not focusable.
 * An arrow moves one visible page, smoothly, and the page always starts at a whole card. An
 * arrow shows only when there is more in its direction; neither shows, and neither does
 * "View all", when every card fits.
 */
export function ProductCarousel({ products, label, header, onViewAll }: Props) {
  const { trackRef, fits, canPrev, canNext, scrollPage } = useCarousel<HTMLUListElement>();
  const prevRef = useRef<HTMLButtonElement>(null);
  const nextRef = useRef<HTMLButtonElement>(null);
  // The arrow that had focus when it was pressed. When the row reaches its end, that arrow
  // disappears; focus then moves to the other arrow instead of falling back to the page.
  const pressed = useRef<Arrow | null>(null);

  useEffect(() => {
    const arrow = pressed.current;
    if (!arrow || (arrow === 'next' ? canNext : canPrev)) return;
    pressed.current = null;
    const focusLost = document.activeElement === null || document.activeElement === document.body;
    if (focusLost) (arrow === 'next' ? prevRef : nextRef).current?.focus();
  }, [canPrev, canNext]);

  function press(arrow: Arrow, event: MouseEvent<HTMLButtonElement>) {
    pressed.current = document.activeElement === event.currentTarget ? arrow : null;
    scrollPage(arrow === 'next' ? 1 : -1);
  }

  return (
    <>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        {header}
        {!fits && (
          <button
            type="button"
            data-testid="group-view-all"
            aria-label={`View all products in ${label}`}
            onClick={onViewAll}
            className={VIEW_ALL}
          >
            View all
          </button>
        )}
      </div>
      <div className="relative">
        {canPrev && (
          <button
            ref={prevRef}
            type="button"
            data-testid="carousel-prev"
            aria-label={`Previous products in ${label}`}
            onClick={(event) => press('prev', event)}
            className={`${ARROW} left-2`}
          >
            <Chevron direction="left" />
          </button>
        )}
        {/* --cards = visible cards; each card's basis is that share of the width, minus the gaps.
            pb-1 leaves room for the cards' shadow, which the clipped track would cut. */}
        <ul
          ref={trackRef}
          data-testid="product-carousel"
          aria-label={`Products in ${label}`}
          className="flex snap-x snap-mandatory gap-3 overflow-hidden pb-1 [--cards:1] motion-safe:scroll-smooth sm:[--cards:2] lg:[--cards:3] xl:[--cards:4]"
        >
          {products.map((product) => (
            <li
              key={product.id}
              className="flex shrink-0 grow-0 basis-[calc((100%_-_(var(--cards)_-_1)_*_0.75rem)_/_var(--cards))] snap-start"
            >
              <ProductCard product={product} />
            </li>
          ))}
        </ul>
        {canNext && (
          <button
            ref={nextRef}
            type="button"
            data-testid="carousel-next"
            aria-label={`Next products in ${label}`}
            onClick={(event) => press('next', event)}
            className={`${ARROW} right-2`}
          >
            <Chevron direction="right" />
          </button>
        )}
      </div>
    </>
  );
}
