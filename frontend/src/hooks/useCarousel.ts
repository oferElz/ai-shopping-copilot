// Carousel state (which arrows show, how far a page moves) from a scroll track's layout.
import { useCallback, useState, useSyncExternalStore } from 'react';

/** The three numbers of a horizontal scroll container that decide the carousel controls. */
export interface TrackMetrics {
  scrollLeft: number;
  clientWidth: number;
  scrollWidth: number;
}

export interface CarouselState {
  /** Every card is visible: no arrows, no "View all". */
  fits: boolean;
  canPrev: boolean;
  canNext: boolean;
}

/** Browsers report fractional scroll positions on zoomed or high-DPI screens. */
const TOLERANCE_PX = 1;

const NO_LAYOUT: CarouselState = { fits: true, canPrev: false, canNext: false };

/**
 * Pure: which controls the carousel needs. A track with no width (not laid out, or no layout
 * engine, as in jsdom) counts as "fits", so no control is shown that could do nothing.
 */
export function carouselState({ scrollLeft, clientWidth, scrollWidth }: TrackMetrics): CarouselState {
  if (clientWidth <= 0) return NO_LAYOUT;
  const maxScroll = scrollWidth - clientWidth;
  if (maxScroll <= TOLERANCE_PX) return NO_LAYOUT;
  return {
    fits: false,
    canPrev: scrollLeft > TOLERANCE_PX,
    canNext: scrollLeft < maxScroll - TOLERANCE_PX,
  };
}

/**
 * Pure: how far one arrow click scrolls. A page is the visible width plus the gap after the last
 * visible card, so the next page starts exactly at a card (scroll-snap keeps it aligned).
 */
export function pageStep(clientWidth: number, gapPx: number): number {
  return clientWidth + gapPx;
}

/** A computed CSS length in px (`"12px"` → 12); anything else (`"normal"`, `""`) → 0. */
export function parsePx(value: string): number {
  const px = /^(-?\d+(?:\.\d+)?)px$/.exec(value.trim());
  return px ? Number(px[1]) : 0;
}

// useSyncExternalStore compares snapshots with Object.is, so the state travels as a bit mask.
const FITS = 1;
const CAN_PREV = 2;
const CAN_NEXT = 4;

function encode(state: CarouselState): number {
  return (state.fits ? FITS : 0) | (state.canPrev ? CAN_PREV : 0) | (state.canNext ? CAN_NEXT : 0);
}

function decode(code: number): CarouselState {
  return { fits: (code & FITS) !== 0, canPrev: (code & CAN_PREV) !== 0, canNext: (code & CAN_NEXT) !== 0 };
}

const NO_LAYOUT_CODE = encode(NO_LAYOUT);

function noop(): void {}

/**
 * Tracks a horizontal scroll container: which arrows are usable, whether everything fits, and
 * a `scrollPage` action. The DOM is read through `useSyncExternalStore`, so the state is
 * re-read after every render and on scroll and resize, without setting state in an effect.
 */
export function useCarousel<T extends HTMLElement>() {
  const [track, setTrack] = useState<T | null>(null);

  const subscribe = useCallback(
    (onChange: () => void) => {
      if (!track) return noop;
      track.addEventListener('scroll', onChange, { passive: true });
      window.addEventListener('resize', onChange);
      // Not in every environment (jsdom has none); window resize still covers the common case.
      const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(onChange);
      observer?.observe(track);
      return () => {
        track.removeEventListener('scroll', onChange);
        window.removeEventListener('resize', onChange);
        observer?.disconnect();
      };
    },
    [track],
  );

  const getSnapshot = useCallback(
    () =>
      track
        ? encode(
            carouselState({
              scrollLeft: track.scrollLeft,
              clientWidth: track.clientWidth,
              scrollWidth: track.scrollWidth,
            }),
          )
        : NO_LAYOUT_CODE,
    [track],
  );

  const code = useSyncExternalStore(subscribe, getSnapshot, () => NO_LAYOUT_CODE);

  const scrollPage = useCallback(
    (direction: 1 | -1) => {
      if (!track) return;
      const step = pageStep(track.clientWidth, parsePx(getComputedStyle(track).columnGap));
      // No `behavior`: the track's CSS decides (smooth, unless the user prefers reduced motion).
      // Optional call: jsdom has no scrollBy.
      track.scrollBy?.({ left: direction * step });
    },
    [track],
  );

  return { trackRef: setTrack, scrollPage, ...decode(code) };
}
