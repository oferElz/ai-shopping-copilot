// Tests for the product card's fields and formatting.
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, test } from 'vitest';
import { product } from '../test/factories.ts';
import { ProductCard } from './ProductCard.tsx';

describe('ProductCard', () => {
  const airpods = product(101); // Apple AirPods Max Silver, 549.99

  test('shows title, description, formatted price and the image', () => {
    render(<ProductCard product={airpods} />);

    expect(screen.getByTestId('product-title')).toHaveTextContent('Apple AirPods Max Silver');
    expect(screen.getByTestId('product-description')).toHaveTextContent(airpods.description);
    expect(screen.getByTestId('product-price')).toHaveTextContent('$549.99');

    const image = screen.getByTestId('product-image');
    expect(image).toHaveAttribute('src', airpods.thumbnail);
    expect(image).toHaveAttribute('alt', 'Apple AirPods Max Silver');
    expect(image).toHaveAttribute('loading', 'lazy');
  });

  test('shows the full description, with no clamp and no hover tooltip', () => {
    const description = Array.from({ length: 30 }, (_, i) => `Sentence ${i + 1} about this product.`).join(' ');
    render(<ProductCard product={{ ...airpods, description }} />);

    const shown = screen.getByTestId('product-description');
    expect(shown.textContent).toBe(description);
    expect(shown.className).not.toMatch(/line-clamp|truncate|text-ellipsis|overflow-hidden|max-h-/);
    expect(shown).not.toHaveAttribute('title');
  });

  test('formats thousands with a separator', () => {
    render(<ProductCard product={product(78)} />); // 1999.99
    expect(screen.getByTestId('product-price')).toHaveTextContent('$1,999.99');
  });

  test('shows the rating when there is one, and nothing when it is null', () => {
    const { unmount } = render(<ProductCard product={airpods} />);
    expect(screen.getByLabelText('Rated 3.5 out of 5')).toBeInTheDocument();
    unmount();

    render(<ProductCard product={product(111)} />); // rating: null
    expect(screen.queryByLabelText(/out of 5/)).not.toBeInTheDocument();
  });

  test('falls back to a labelled placeholder when the image fails to load', () => {
    render(<ProductCard product={airpods} />);
    fireEvent.error(screen.getByRole('img', { name: airpods.title }));

    const fallback = screen.getByRole('img', { name: airpods.title });
    expect(fallback.tagName).toBe('DIV');
    expect(fallback).toHaveTextContent('No image');
  });
});
