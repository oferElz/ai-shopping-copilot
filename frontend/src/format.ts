// Display formats for the product cards.

const priceFormat = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });

/** `549.99` → `$549.99`; `1999.99` → `$1,999.99`. */
export function formatPrice(price: number): string {
  return priceFormat.format(price);
}

/** Category slug → words: `mens-shoes` → `mens shoes`. */
export function formatCategory(slug: string): string {
  return slug.replace(/-/g, ' ');
}
