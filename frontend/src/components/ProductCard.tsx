// One product card: image, title, description, price, category and rating.
import { useState } from 'react';
import type { ProductCard as ProductCardData } from '../api/client.ts';
import { formatCategory, formatPrice } from '../format.ts';

/**
 * One product. It fills its cell (`w-full`; the cell stretches to the row's tallest card), so all
 * cards in a carousel row or grid row have the same height. The description is shown in full,
 * and the price row is pushed to the bottom.
 */
export function ProductCard({ product }: { product: ProductCardData }) {
  // Remember which URL failed, so a new thumbnail gets a fresh try without an effect.
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const imageFailed = failedSrc === product.thumbnail;

  return (
    <article
      data-testid="product-card"
      className="flex w-full flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm"
    >
      {/* The image sits absolutely inside a clipped 4:3 box: a loaded image can't stretch the box,
          so every card's image area has the same shape whatever the thumbnail's size. */}
      <div className="relative aspect-[4/3] w-full shrink-0 overflow-hidden bg-slate-50">
        {imageFailed ? (
          <div
            data-testid="product-image"
            role="img"
            aria-label={product.title}
            className="absolute inset-0 flex items-center justify-center p-2 text-center text-xs text-slate-500"
          >
            No image
          </div>
        ) : (
          <img
            data-testid="product-image"
            src={product.thumbnail}
            alt={product.title}
            loading="lazy"
            decoding="async"
            width={300}
            height={225}
            className="absolute inset-0 h-full w-full object-contain p-2"
            onError={() => setFailedSrc(product.thumbnail)}
          />
        )}
      </div>
      <div className="flex flex-1 flex-col gap-1 p-3">
        <span className="text-[11px] tracking-wide text-slate-500 uppercase">
          {formatCategory(product.category)}
        </span>
        <h4 data-testid="product-title" className="text-sm leading-snug font-semibold text-slate-900">
          {product.title}
        </h4>
        <p data-testid="product-description" className="text-xs leading-relaxed text-slate-600">
          {product.description}
        </p>
        <div className="mt-auto flex items-end justify-between gap-2 pt-2">
          <span data-testid="product-price" className="text-base font-semibold text-slate-900">
            {formatPrice(product.price)}
          </span>
          {product.rating !== null && (
            <span
              className="text-xs text-amber-700"
              aria-label={`Rated ${product.rating.toFixed(1)} out of 5`}
            >
              ★ {product.rating.toFixed(1)}
            </span>
          )}
        </div>
      </div>
    </article>
  );
}
