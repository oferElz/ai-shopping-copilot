/// <reference lib="dom" />
// (DOM types for the callbacks that run in the browser, e.g. `evaluateAll`.)
import { expect, test, type Browser, type Locator, type Page } from '@playwright/test';

// Runs against the real backend started by playwright.config.ts with LLM_PROVIDER=fake
// (RuleBasedFakeLlm) and CATALOG_PROVIDER=fake (real DummyJSON products from the fixture).
// The tests share one fresh database and run in order.

// A 1x1 PNG: product images come from cdn.dummyjson.com, which the e2e run must not depend on.
const PIXEL = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=',
  'base64',
);

test.describe.configure({ mode: 'serial' });

let page: Page;
let firstChatUrl = '';

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage();
  await page.route('https://cdn.dummyjson.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'image/png', body: PIXEL }),
  );
});

test.afterAll(async () => {
  await page.close();
});

async function send(text: string): Promise<void> {
  await page.getByTestId('composer-input').fill(text);
  await page.getByTestId('composer-send').click();
}

function lastAssistant(): Locator {
  return page.getByTestId('message-assistant').last();
}

async function expectFullCards(scope: Locator): Promise<void> {
  const cards = scope.getByTestId('product-card');
  await expect(cards.first()).toBeVisible();
  const count = await cards.count();
  expect(count).toBeGreaterThan(0);
  for (let i = 0; i < count; i++) {
    const card = cards.nth(i);
    await expect(card.getByTestId('product-title')).not.toBeEmpty();
    await expect(card.getByTestId('product-description')).not.toBeEmpty();
    await expect(card.getByTestId('product-price')).toHaveText(/^\$\d[\d,]*\.\d{2}$/);
    const image = card.getByTestId('product-image');
    await expect(image).toBeVisible();
    await expect(image).toHaveAttribute('src', /^https:\/\/cdn\.dummyjson\.com\//);
    await expect(image).toHaveAttribute('alt', /\S/);
  }
}

test('sending "laptop" shows product cards with title, description, price and image', async () => {
  await page.goto('/');
  await send('laptop');

  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]{36}$/);
  firstChatUrl = page.url();
  await expect(page.getByTestId('message-user')).toHaveText(['laptop']);
  const reply = lastAssistant();
  await expect(reply.getByTestId('product-group')).toHaveCount(1);
  await expectFullCards(reply);
  await expect(reply.getByTestId('product-title').first()).toContainText(/MacBook|Matebook|Yoga/);
  await expect(page.getByTestId('chat-list-item')).toHaveText(['laptop']);
});

test('a reload shows the same chat and cards', async () => {
  const titlesBefore = await lastAssistant().getByTestId('product-title').allTextContents();
  await page.reload();
  await expect(page).toHaveURL(firstChatUrl);
  await expect(page.getByTestId('message-user')).toHaveText(['laptop']);
  await expectFullCards(lastAssistant());
  await expect(lastAssistant().getByTestId('product-title')).toHaveText(titlesBefore);
});

test('a new chat appears in the chat list', async () => {
  await page.getByTestId('new-chat-button').click();
  await expect(page).not.toHaveURL(firstChatUrl);
  await expect(page.getByTestId('message-user')).toHaveCount(0);

  await send('smartphone');
  await expectFullCards(lastAssistant());
  await expect(page.getByTestId('chat-list-item')).toHaveText(['smartphone', 'laptop']);
});

test('reopening the first chat and sending a follow-up works', async () => {
  await page.getByTestId('chat-list-item').filter({ hasText: 'laptop' }).click();
  await expect(page).toHaveURL(firstChatUrl);
  await expect(page.getByTestId('message-user')).toHaveText(['laptop']);

  await send('groceries');
  await expect(page.getByTestId('message-user')).toHaveText(['laptop', 'groceries']);
  await expect(page.getByTestId('message-assistant')).toHaveCount(2);
  await expect(page.getByTestId('product-group')).toHaveCount(2);
  await expectFullCards(lastAssistant());
  // The follow-up made this the most recently updated chat.
  await expect(page.getByTestId('chat-list-item')).toHaveText(['laptop', 'smartphone']);
});

// The fake model answers any message containing "flight" with text only, so this checks how a
// text-only reply renders, not the real out-of-catalog handling (that is the evals' job).
test('a text-only reply renders with no cards', async () => {
  await send('a flight to Tokyo');
  await expect(page.getByTestId('message-user')).toHaveCount(3);
  const reply = lastAssistant();
  await expect(reply).not.toHaveText('');
  await expect(reply).not.toContainText('Searching');
  await expect(reply.getByTestId('product-card')).toHaveCount(0);
  await expect(page.getByTestId('error-banner')).toHaveCount(0);
});

// ---------- Product groups ----------
// The fake model searches with the message as one keyword and shows one group per search,
// labeled with the message. In the fake catalog "apple" matches 6 products, "kiwi" 1 and
// "unicorn" none. Desktop Chrome is 1280 px wide, where 4 cards fit in a row.

const APPLE_CARDS = 6;

function appleGroup(): Locator {
  return page
    .getByTestId('product-group')
    .filter({ has: page.getByRole('heading', { name: 'apple', exact: true }) });
}

interface CardMetrics {
  top: number;
  height: number;
  description: string;
  descriptionClipped: boolean;
  lineClamp: string;
  tooltip: boolean;
  priceToBottom: number;
}

async function cardMetrics(scope: Locator): Promise<CardMetrics[]> {
  await expect(scope.getByTestId('product-card').first()).toBeVisible();
  return scope.getByTestId('product-card').evaluateAll((cards) =>
    cards.map((card) => {
      const box = card.getBoundingClientRect();
      const description = card.querySelector<HTMLElement>('[data-testid="product-description"]');
      const price = card.querySelector<HTMLElement>('[data-testid="product-price"]');
      if (!description || !price) throw new Error('card without description or price');
      return {
        top: Math.round(box.top),
        height: Math.round(box.height),
        description: description.textContent ?? '',
        descriptionClipped: description.scrollHeight > description.clientHeight + 1,
        lineClamp: getComputedStyle(description).getPropertyValue('-webkit-line-clamp'),
        tooltip: card.hasAttribute('title') || description.hasAttribute('title'),
        priceToBottom: Math.round(box.bottom - price.getBoundingClientRect().bottom),
      };
    }),
  );
}

/** The descriptions the API stored for the "apple" group, in card order. */
async function apiDescriptions(): Promise<string[]> {
  const chatId = new URL(page.url()).pathname.split('/').pop() ?? '';
  const response = await page.request.get(`/api/chats/${chatId}`);
  expect(response.ok()).toBe(true);
  const chat = (await response.json()) as {
    messages: { groups: { label: string; products: { description: string }[] }[] }[];
  };
  const group = chat.messages.flatMap((m) => m.groups).find((g) => g.label === 'apple');
  expect(group).toBeDefined();
  return (group?.products ?? []).map((p) => p.description);
}

/** Cards grouped into visual rows (same top edge). */
function rows(metrics: CardMetrics[]): CardMetrics[][] {
  const byTop = new Map<number, CardMetrics[]>();
  for (const card of metrics) byTop.set(card.top, [...(byTop.get(card.top) ?? []), card]);
  return [...byTop.values()];
}

async function box(locator: Locator): Promise<{ x: number; y: number; width: number; height: number }> {
  const found = await locator.boundingBox();
  if (!found) throw new Error('element not laid out');
  return found;
}

/** Black at this opacity, as Chrome reports it (Tailwind 4 writes colors in oklab). */
function blackAt(alpha: string): RegExp {
  const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&');
  const forms = [`rgba(0, 0, 0, ${alpha})`, `oklab(0 0 0 / ${alpha})`].map(escape);
  return new RegExp(`^(${forms.join('|')})$`);
}

/** Distance from a card's left edge to the track's: 0 when the card starts the visible page. */
async function offsetFromTrackStart(card: Locator, track: Locator): Promise<number> {
  return Math.round((await box(card)).x - (await box(track)).x);
}

test('a group shows as a carousel by default, with "View all" on the right and no filter chips', async () => {
  await page.getByTestId('new-chat-button').click();
  await expect(page.getByTestId('message-user')).toHaveCount(0);
  await send('apple');

  const group = appleGroup();
  await expect(group).toHaveCount(1);
  await expect(group.getByTestId('product-carousel')).toBeVisible();
  await expect(group.getByTestId('product-grid')).toHaveCount(0);
  await expect(group.getByTestId('product-card')).toHaveCount(APPLE_CARDS);
  await expect(group.getByRole('list', { name: 'Search filters' })).toHaveCount(0);
  await expect(group).not.toContainText('“apple”'); // the old keyword chip

  // "View all" sits in the header, aligned with the right edge of the row.
  const trackBox = await box(group.getByTestId('product-carousel'));
  const viewAll = await box(group.getByTestId('group-view-all'));
  expect(Math.abs(viewAll.x + viewAll.width - (trackBox.x + trackBox.width))).toBeLessThanOrEqual(1);
  expect(viewAll.y + viewAll.height).toBeLessThanOrEqual(trackBox.y);

  // 4 cards fit at 1280 px: the 4th ends inside the track, the 5th starts at its edge.
  const cards = group.getByTestId('product-card');
  const fourth = await box(cards.nth(3));
  const fifth = await box(cards.nth(4));
  expect(fourth.x + fourth.width).toBeLessThanOrEqual(trackBox.x + trackBox.width + 1);
  expect(fifth.x).toBeGreaterThanOrEqual(trackBox.x + trackBox.width - 1);
});

test('round, semi-transparent arrows on the row edges are the only way to move it', async () => {
  const group = appleGroup();
  const track = group.getByTestId('product-carousel');
  const cards = group.getByTestId('product-card');
  const prev = group.getByTestId('carousel-prev');
  const next = group.getByTestId('carousel-next');

  // At the start there is nothing to the left: only "next", over the right edge, centered.
  await expect(prev).toHaveCount(0);
  await expect(next).toBeVisible();
  await expect(next).toHaveAccessibleName('Next products in apple');
  const trackBox = await box(track);
  const nextBox = await box(next);
  expect(nextBox.x + nextBox.width).toBeLessThanOrEqual(trackBox.x + trackBox.width);
  expect(nextBox.x + nextBox.width).toBeGreaterThan(trackBox.x + trackBox.width - 24);
  const rowCenter = trackBox.y + trackBox.height / 2;
  expect(Math.abs(nextBox.y + nextBox.height / 2 - rowCenter)).toBeLessThanOrEqual(3);
  await expect(next).toHaveCSS('border-radius', /^(9999|33554400|3\.35544e\+07)px$|^50%$/);
  await expect(next).toHaveCSS('background-color', blackAt('0.4'));
  await expect(next).toHaveCSS('color', 'rgb(255, 255, 255)');
  await next.hover();
  await expect(next).toHaveCSS('background-color', blackAt('0.6')); // darker on hover

  // No scrollbar, and the wheel (or a trackpad) does not move the row.
  await expect(track).toHaveCSS('overflow-x', 'hidden');
  // A horizontal scrollbar would take its height (10+ px) from the track's client area;
  // clientHeight is rounded to whole pixels.
  const scrollbarHeight = await track.evaluate((el) => el.getBoundingClientRect().height - el.clientHeight);
  expect(Math.abs(scrollbarHeight)).toBeLessThan(1);
  await cards.nth(1).hover();
  await page.mouse.wheel(400, 0);
  await page.keyboard.down('Shift');
  await page.mouse.wheel(0, 400);
  await page.keyboard.up('Shift');
  await page.waitForTimeout(400);
  expect(await track.evaluate((el) => el.scrollLeft)).toBe(0);

  // The row is not focusable and never outlined; clicking a card focuses nothing in it.
  await expect(track).not.toHaveAttribute('tabindex');
  await cards.nth(1).click();
  expect(await track.evaluate((el) => el.contains(document.activeElement))).toBe(false);
  await expect(track).toHaveCSS('outline-style', 'none');

  // One page = 4 cards; only 2 are left, so "next" reaches the end and snaps to a whole card.
  await next.click();
  await expect(next).toHaveCount(0);
  await expect(prev).toBeVisible();
  await expect(prev).toHaveAccessibleName('Previous products in apple');
  await expect.poll(() => offsetFromTrackStart(cards.nth(2), track)).toBe(0);
  await expect(cards.last()).toBeInViewport();
  const prevBox = await box(prev);
  expect(prevBox.x).toBeGreaterThanOrEqual(trackBox.x);
  expect(prevBox.x).toBeLessThan(trackBox.x + 24);
  expect(Math.abs(prevBox.y + prevBox.height / 2 - rowCenter)).toBeLessThanOrEqual(3);

  // From the keyboard: "prev" back to the start; it disappears and focus moves to "next".
  await prev.focus();
  await page.keyboard.press('Enter');
  await expect(prev).toHaveCount(0);
  await expect(next).toBeFocused();
  await expect.poll(() => offsetFromTrackStart(cards.first(), track)).toBe(0);
  await expect(cards.first()).toBeInViewport();
});

test('cards in the carousel row have equal height, the full description and the price at the bottom', async () => {
  const metrics = await cardMetrics(appleGroup());
  expect(metrics).toHaveLength(APPLE_CARDS);
  // The descriptions have different lengths, so only stretching gives every card one height.
  expect(new Set(metrics.map((m) => m.description.length)).size).toBeGreaterThan(1);
  expect(new Set(metrics.map((m) => m.top)).size).toBe(1);
  expect(new Set(metrics.map((m) => m.height)).size).toBe(1);
  expect(new Set(metrics.map((m) => m.priceToBottom)).size).toBe(1);

  expect(metrics.map((m) => m.description)).toEqual(await apiDescriptions());
  for (const card of metrics) {
    expect(card.descriptionClipped).toBe(false);
    expect(card.lineClamp).toBe('none');
    expect(card.tooltip).toBe(false);
  }
});

test('"View all" turns that group into a grid with no way back, with equal-height rows', async () => {
  const group = appleGroup();
  await group.getByTestId('group-view-all').click();

  await expect(group.getByTestId('product-grid')).toBeVisible();
  await expect(group.getByTestId('product-carousel')).toHaveCount(0);
  await expect(group.getByRole('button')).toHaveCount(0); // no "View all", no arrows, no way back
  await expect(group.getByTestId('product-card')).toHaveCount(APPLE_CARDS);

  const metrics = await cardMetrics(group);
  const gridRows = rows(metrics);
  expect(gridRows.map((row) => row.length)).toEqual([4, 2]);
  for (const row of gridRows) {
    expect(new Set(row.map((m) => m.height)).size).toBe(1);
    expect(new Set(row.map((m) => m.priceToBottom)).size).toBe(1);
  }
  expect(metrics.map((m) => m.description)).toEqual(await apiDescriptions());
  expect(metrics.every((m) => !m.descriptionClipped)).toBe(true);
});

test('sending a new message turns every group back into a carousel', async () => {
  await expect(appleGroup().getByTestId('product-grid')).toBeVisible();
  await send('kiwi');
  await expect(page.getByTestId('message-assistant')).toHaveCount(2);
  await expect(lastAssistant().getByTestId('product-card')).toHaveCount(1);

  await expect(appleGroup().getByTestId('product-carousel')).toBeVisible();
  await expect(appleGroup().getByTestId('product-grid')).toHaveCount(0);
  // A group whose cards all fit has no "View all" and no arrows.
  await expect(lastAssistant().getByTestId('group-view-all')).toHaveCount(0);
  await expect(lastAssistant().getByTestId('carousel-next')).toHaveCount(0);
});

test('a reload and reopening the chat both show the carousel again', async () => {
  await appleGroup().getByTestId('group-view-all').click();
  await expect(appleGroup().getByTestId('product-grid')).toBeVisible();
  await page.reload();
  await expect(appleGroup().getByTestId('product-carousel')).toBeVisible();
  await expect(appleGroup().getByTestId('product-grid')).toHaveCount(0);

  await appleGroup().getByTestId('group-view-all').click();
  await expect(appleGroup().getByTestId('product-grid')).toBeVisible();
  const appleChatUrl = page.url();
  await page.getByTestId('chat-list-item').filter({ hasText: 'laptop' }).click();
  await expect(page).toHaveURL(firstChatUrl);
  await page.getByTestId('chat-list-item').filter({ hasText: 'apple' }).click();
  await expect(page).toHaveURL(appleChatUrl);
  await expect(appleGroup().getByTestId('product-carousel')).toBeVisible();
  await expect(appleGroup().getByTestId('product-grid')).toHaveCount(0);
});

test('a request with no matches shows its group with "No matches found"', async () => {
  await send('unicorn');
  await expect(page.getByTestId('message-assistant')).toHaveCount(3);
  const reply = lastAssistant();
  const group = reply.getByTestId('product-group');
  await expect(group).toHaveCount(1);
  await expect(group.getByRole('heading', { name: 'unicorn', exact: true })).toBeVisible();
  await expect(group.getByTestId('group-no-matches')).toHaveText('No matches found');
  await expect(group.getByTestId('product-carousel')).toHaveCount(0);
  await expect(group.getByTestId('product-card')).toHaveCount(0);
  // The user never sees result counts.
  await expect(reply).not.toContainText(/\d+ (of|results?)\b/);
});

// ---------- Related groups ----------
// RuleBasedFakeLlm: "alternatives" adds the same search with `related: true`; the server makes
// its group "related", and the UI shows it after the matches under its own heading.

async function expectRelatedAfterMatches(reply: Locator): Promise<void> {
  const groups = reply.getByTestId('product-group');
  await expect(groups).toHaveCount(2);
  await expect(groups.nth(0)).toHaveAttribute('data-kind', 'match');
  await expect(groups.nth(1)).toHaveAttribute('data-kind', 'related');

  const related = reply.getByTestId('related-groups');
  await expect(related).toHaveCount(1);
  await expect(related.getByRole('heading', { level: 3, name: 'Other options you might consider' })).toBeVisible();
  await expect(related.getByRole('heading', { level: 4, name: 'Similar to laptop alternatives' })).toBeVisible();
  await expect(related.getByTestId('product-group')).toHaveCount(1);
  await expect(related.getByTestId('product-carousel')).toBeVisible();
  await expectFullCards(related);

  const matchBox = await box(groups.nth(0));
  const relatedBox = await box(related);
  expect(relatedBox.y).toBeGreaterThanOrEqual(matchBox.y + matchBox.height);
}

test('related options show after the matches under "Other options you might consider", also after a reload', async () => {
  await send('laptop alternatives');
  await expect(page.getByTestId('message-assistant')).toHaveCount(4);
  await expectRelatedAfterMatches(lastAssistant());
  await expect(lastAssistant().getByTestId('product-group').nth(0).getByRole('heading', { level: 3 })).toHaveText(
    'laptop alternatives',
  );

  await page.reload();
  await expect(page.getByTestId('message-assistant')).toHaveCount(4);
  await expectRelatedAfterMatches(lastAssistant());
});

// ---------- One vertical scrollbar ----------
// The app fills exactly the window: only the messages area scrolls; the page never does, so
// the sidebar, the chat header and the message box stay in place.

interface PageScroll {
  documentHeight: number;
  windowHeight: number;
  pageScrollY: number;
  messagesScrollHeight: number;
  messagesClientHeight: number;
}

/** Scrolls the messages area to `to` and measures the page and the messages area. */
async function measureScroll(target: Page, to: 'top' | 'bottom'): Promise<PageScroll> {
  return target.evaluate((where) => {
    // The messages area is the scrollable ancestor of the messages.
    let area = document.querySelector<HTMLElement>('[data-testid="message-user"]');
    while (area && !['auto', 'scroll'].includes(getComputedStyle(area).overflowY)) {
      area = area.parentElement;
    }
    if (!area) throw new Error('no scrollable messages area');
    area.scrollTop = where === 'top' ? 0 : area.scrollHeight;
    // A user scrolling the page itself (wheel over the header, keyboard End) would do this.
    window.scrollTo(0, document.documentElement.scrollHeight);
    const doc = document.scrollingElement ?? document.documentElement;
    return {
      documentHeight: doc.scrollHeight,
      windowHeight: window.innerHeight,
      pageScrollY: window.scrollY,
      messagesScrollHeight: area.scrollHeight,
      messagesClientHeight: area.clientHeight,
    };
  }, to);
}

async function expectOnlyMessagesScroll(target: Page, label: string): Promise<void> {
  for (const to of ['top', 'bottom'] as const) {
    const m = await measureScroll(target, to);
    expect(m.documentHeight, `${label}, ${to}: page taller than the window`).toBeLessThanOrEqual(m.windowHeight);
    expect(m.pageScrollY, `${label}, ${to}: the page scrolled`).toBe(0);
    expect(m.messagesScrollHeight, `${label}: the messages area should scroll`).toBeGreaterThan(m.messagesClientHeight);
    await expect(target.getByRole('heading', { level: 1 })).toBeInViewport({ ratio: 1 });
    await expect(target.getByTestId('composer-input')).toBeInViewport({ ratio: 1 });
    const composer = await box(target.getByTestId('composer-input'));
    // No empty space below the message box: its form ends at the window's bottom edge.
    const formBottom = await target
      .getByTestId('composer-input')
      .evaluate((el) => el.closest('form')?.getBoundingClientRect().bottom ?? 0);
    expect(Math.round(formBottom), `${label}: space below the message box`).toBe(m.windowHeight);
    expect(composer.y + composer.height).toBeLessThanOrEqual(m.windowHeight);
  }
}

/** An absolutely positioned, visually hidden element at the end of the chat, like the old
 * filter chips' `sr-only` labels that made the page taller than the window. */
async function addHiddenLabelAtTheEnd(target: Page): Promise<void> {
  await target.evaluate(() => {
    const last = Array.from(document.querySelectorAll('[data-testid="message-assistant"]')).at(-1);
    const label = document.createElement('span');
    label.textContent = 'hidden label';
    label.style.cssText =
      'position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0';
    last?.append(label);
  });
}

let longChatUrl = '';

async function openPage(browser: Browser, width: number, height: number): Promise<Page> {
  const opened = await browser.newPage({ viewport: { width, height } });
  await opened.route('https://cdn.dummyjson.com/**', (route) =>
    route.fulfill({ status: 200, contentType: 'image/png', body: PIXEL }),
  );
  return opened;
}

test('desktop: only the messages area scrolls in a long chat, with carousels and a grid', async ({ browser }) => {
  const desktop = await openPage(browser, 1280, 720);
  try {
    await desktop.goto('/');
    for (const [i, text] of ['apple', 'kiwi', 'apple', 'laptop', 'apple', 'apple'].entries()) {
      await desktop.getByTestId('composer-input').fill(text);
      await desktop.getByTestId('composer-send').click();
      await expect(desktop.getByTestId('message-assistant')).toHaveCount(i + 1);
      await expect(desktop.getByTestId('message-assistant').last()).not.toContainText('Searching');
    }
    longChatUrl = desktop.url();
    await expect(desktop.getByRole('complementary')).toBeInViewport();

    await expectOnlyMessagesScroll(desktop, 'desktop, carousels');
    await desktop.getByTestId('group-view-all').last().click();
    await expect(desktop.getByTestId('product-grid')).toHaveCount(1);
    await expectOnlyMessagesScroll(desktop, 'desktop, a grid open');
    await addHiddenLabelAtTheEnd(desktop);
    await expectOnlyMessagesScroll(desktop, 'desktop, an sr-only label at the end');
    await expect(desktop.getByRole('complementary')).toBeInViewport();

    await desktop.reload();
    await expect(desktop.getByTestId('product-card').first()).toBeVisible();
    await expectOnlyMessagesScroll(desktop, 'desktop, after a reload');
  } finally {
    await desktop.close();
  }
});

test('mobile: only the messages area scrolls, also with the chat list drawer open', async ({ browser }) => {
  expect(longChatUrl).not.toBe('');
  const mobile = await openPage(browser, 390, 844);
  try {
    await mobile.goto(longChatUrl);
    await expect(mobile.getByTestId('product-card').first()).toBeVisible();
    await expect(mobile.getByRole('button', { name: 'Open chat list' })).toBeInViewport();

    await expectOnlyMessagesScroll(mobile, 'mobile, carousels');
    await mobile.getByTestId('group-view-all').last().click();
    await expect(mobile.getByTestId('product-grid')).toHaveCount(1);
    await expectOnlyMessagesScroll(mobile, 'mobile, a grid open');
    await addHiddenLabelAtTheEnd(mobile);
    await expectOnlyMessagesScroll(mobile, 'mobile, an sr-only label at the end');

    await mobile.getByRole('button', { name: 'Open chat list' }).click();
    await expect(mobile.getByTestId('new-chat-button')).toBeInViewport();
    await expectOnlyMessagesScroll(mobile, 'mobile, drawer open');
    await expect(mobile.getByRole('button', { name: 'Close chat list' })).toBeInViewport();
  } finally {
    await mobile.close();
  }
});
