// Tests for the carousel's arrow and paging rules.
import { describe, expect, test } from 'vitest';
import { carouselState, pageStep, parsePx } from './useCarousel.ts';

describe('carouselState', () => {
  test('no layout (width 0, as in jsdom or a hidden element) counts as "fits"', () => {
    expect(carouselState({ scrollLeft: 0, clientWidth: 0, scrollWidth: 0 })).toEqual({
      fits: true,
      canPrev: false,
      canNext: false,
    });
  });

  test('everything fits: no arrows', () => {
    expect(carouselState({ scrollLeft: 0, clientWidth: 900, scrollWidth: 900 })).toEqual({
      fits: true,
      canPrev: false,
      canNext: false,
    });
  });

  test('a sub-pixel overflow still fits (rounding on zoomed screens)', () => {
    expect(carouselState({ scrollLeft: 0, clientWidth: 900, scrollWidth: 900.8 }).fits).toBe(true);
  });

  test('more cards than fit, at the start: next only', () => {
    expect(carouselState({ scrollLeft: 0, clientWidth: 900, scrollWidth: 2000 })).toEqual({
      fits: false,
      canPrev: false,
      canNext: true,
    });
  });

  test('in the middle: both arrows', () => {
    expect(carouselState({ scrollLeft: 500, clientWidth: 900, scrollWidth: 2000 })).toEqual({
      fits: false,
      canPrev: true,
      canNext: true,
    });
  });

  test('at the end: prev only', () => {
    expect(carouselState({ scrollLeft: 1100, clientWidth: 900, scrollWidth: 2000 })).toEqual({
      fits: false,
      canPrev: true,
      canNext: false,
    });
  });

  test('within 1px of either end counts as the end', () => {
    expect(carouselState({ scrollLeft: 0.6, clientWidth: 900, scrollWidth: 2000 }).canPrev).toBe(false);
    expect(carouselState({ scrollLeft: 1099.4, clientWidth: 900, scrollWidth: 2000 }).canNext).toBe(false);
  });
});

describe('pageStep', () => {
  test('one visible page plus the gap, so the next page starts at a card', () => {
    // 3 cards of 292px with 12px gaps: 3*292 + 2*12 = 900 wide; card 4 starts at 3*(292+12) = 912.
    expect(pageStep(900, 12)).toBe(912);
    expect(pageStep(320, 0)).toBe(320);
  });
});

describe('parsePx', () => {
  test('reads px lengths and treats anything else as 0', () => {
    expect(parsePx('12px')).toBe(12);
    expect(parsePx(' 0.75px ')).toBe(0.75);
    expect(parsePx('normal')).toBe(0);
    expect(parsePx('0.75rem')).toBe(0);
    expect(parsePx('')).toBe(0);
  });
});
