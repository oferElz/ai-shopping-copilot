// Stubs a carousel track's layout, which jsdom does not compute.
import { fireEvent } from '@testing-library/react';
import { onTestFinished, vi } from 'vitest';

/** The width each stubbed card takes in a track. */
export const CARD_WIDTH = 250;

/**
 * jsdom computes no layout. For the current test, every element gets a visible width of
 * `visibleCards` cards, and a scroll track is as wide as all its cards, so the carousel sees
 * "everything fits" or "more cards than fit" exactly as a browser would report it. Also adds the
 * `scrollBy` that jsdom lacks, as a spy. Everything is restored when the test ends.
 */
export function stubTrackLayout({ visibleCards }: { visibleCards: number }) {
  const clientWidth = visibleCards * CARD_WIDTH;
  const clientWidthSpy = vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(clientWidth);
  const scrollWidthSpy = vi
    .spyOn(Element.prototype, 'scrollWidth', 'get')
    .mockImplementation(function (this: Element) {
      return Math.max(clientWidth, this.childElementCount * CARD_WIDTH);
    });
  const scrollBy = vi.fn();
  Object.defineProperty(Element.prototype, 'scrollBy', { value: scrollBy, configurable: true, writable: true });

  onTestFinished(() => {
    clientWidthSpy.mockRestore();
    scrollWidthSpy.mockRestore();
    Reflect.deleteProperty(Element.prototype, 'scrollBy');
  });
  return { clientWidth, scrollBy };
}

/** Moves a track's scroll position, as a finished arrow scroll would, and fires the scroll event. */
export function scrollTrackTo(track: HTMLElement, left: number): void {
  Object.defineProperty(track, 'scrollLeft', { value: left, configurable: true });
  fireEvent.scroll(track);
}
