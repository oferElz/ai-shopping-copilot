# AI Shopping Copilot

Describe what you want in a chat and get real products from the
[DummyJSON Products API](https://dummyjson.com/docs/products), shown as cards inside the chat.

![Chat with product carousel](docs/images/chat-carousel.png)

- **Backend:** Python 3.13, FastAPI (async), SQLite, and Gemini driven by a tool-calling loop
  written for this app.
- **Frontend:** React 19, TypeScript, Vite, React Router, TanStack Query, Tailwind.

---

## Features

| Assignment item | How it works |
|---|---|
| **Chat** | Send a request in plain language and follow up in the same chat ("only Samsung", "cheaper ones", "up to $1500 then") |
| **Product discovery** | The model reads the request; the server runs typed searches against DummyJSON and decides which data reaches the screen |
| **Product cards** | Title, full description, price and image. Each group is a one-row carousel with a "View all" grid; "No matches found" when nothing fits |
| **Persistence** | Chats live in SQLite on the server. The chat id is in the URL (`/chat/:id`), so a refresh reloads the same chat |
| **Conversation management** | New chat, a list of past chats (newest first), reopen and continue any of them |
| **Tests** | pytest, Vitest, Playwright end-to-end, and a real-model eval suite that measures pass rates |

![A group switched to the "View all" grid](docs/images/view-all-grid.png)

---

## Quick start

### Prerequisites

- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 for you). Tested with uv 0.13.
- Node.js and npm. Tested with Node 26.13 and npm 11.3.
- A free Gemini API key from [Google AI Studio](https://aistudio.google.com) (**Get API key**
  → **Create API key**). Only the real app and the evals need it; tests and e2e don't.

### Get the code

```bash
git clone https://github.com/oferElz/ai-shopping-copilot.git
cd ai-shopping-copilot
```

### Configure

From the repo root:

```bash
cp .env.example .env        # Windows PowerShell: Copy-Item .env.example .env
```

Then edit `.env`. It is gitignored; never commit it. `.env.example` lists every setting with a
one-line explanation; the main ones:

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | empty | Your key. Required when `LLM_PROVIDER=gemini` (the backend refuses to start without it and says why) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | The model. It is configurable; the eval results below are for the default. **If you change it, run the eval suite again** |
| `LLM_PROVIDER` / `CATALOG_PROVIDER` | `gemini` / `dummyjson` | `fake` = a deterministic model / the fixture catalog (no key, no network) |
| `EVAL_DELAY_SECONDS` | `20` | Pause between eval runs. 20 s stays under the free-tier rate limit; 5 s caused 429 errors |
| `EVAL_REPEATS` | `3` | Runs per eval case |

The defaults live in `backend/app/config.py` (for example `DATABASE_PATH`, default
`backend/data/chat.db`). Environment variables override `.env`: a `GEMINI_API_KEY`
exported in your shell wins.

### Install and run

```bash
cd backend && uv sync
cd ../frontend && npm install
```

Two terminals:

```bash
# 1) backend on http://localhost:8000 (API docs at /docs)
cd backend
uv run uvicorn app.main:app --reload --port 8000

# 2) frontend on http://localhost:5173 (proxies /api to the backend)
cd frontend
npm run dev
```

Open http://localhost:5173.

- **No key, no network:** start the backend with the fakes.
  ```bash
  LLM_PROVIDER=fake CATALOG_PROVIDER=fake uv run uvicorn app.main:app --port 8000
  # Windows PowerShell:
  $env:LLM_PROVIDER="fake"; $env:CATALOG_PROVIDER="fake"; uv run uvicorn app.main:app --port 8000
  ```
- **No backend at all:** `npm run dev:mock` serves the UI with a mock API in the browser (MSW).

### Tests

```bash
# backend: no network, no model
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy app

# frontend
cd frontend
npm run test
npm run lint && npm run typecheck && npm run build

# end-to-end: starts the real backend (fake model and catalog, temp database) and Vite
cd frontend
npx playwright install chromium   # first time only
npm run e2e                        # ports 8000 and 5173 must be free

# evals: real Gemini + live DummyJSON; uses your free quota
cd backend
uv run pytest -m eval -s                     # 19 cases x 3 runs, about 30 minutes
EVAL_REPEATS=1 uv run pytest -m eval -s      # one run per case, about 7 minutes
GEMINI_MODEL=<id> uv run pytest -m eval -s   # measure another model without editing .env
```

About the evals:
- `uv run pytest` never runs them. They are skipped when `GEMINI_API_KEY` is missing or blank
  (`GEMINI_API_KEY= uv run pytest -m eval -rs` shows the skip; unsetting the variable is not
  enough when the key is in `.env`).
- A 429 or 503 gets one retry after 60 s. A second 429 stops the eval run (the daily quota is
  used up) and prints what ran.

---

## Architecture

![Architecture](docs/images/architecture.png)

```
React + TS (Vite)                FastAPI (async)                              External
┌──────────────────┐  /api/*   ┌──────────────────────────────────────────┐
│ Sidebar (chats)  │ ────────▶ │ routes ─▶ ChatService                    │
│ Chat view        │           │             ├─▶ ChatRepository ─────────▶│ SQLite file
│ Product cards    │ ◀──────── │             └─▶ ShoppingAgent (tool loop)│
│ TanStack Query   │   JSON    │                   ├─▶ LlmClient ────────▶│ Gemini API
└──────────────────┘           │                   └─▶ ProductCatalog ───▶│ DummyJSON
                               └──────────────────────────────────────────┘
        The composition root (backend/app/wiring.py) is the only place that knows concrete classes.
```

### Components

| Component | Where | What it owns |
|---|---|---|
| 4 REST endpoints | `backend/app/api/` | Create, list, open and send: exactly what the assignment asks |
| `ChatService` | `backend/app/services/` | The message lifecycle: one reply at a time per chat, retry rules, chat titles, settling stuck replies |
| `SqliteChatRepository` + Alembic | `backend/app/persistence/` | Chats and messages in SQLite, transactions, startup checks and migrations |
| `ToolLoopShoppingAgent` + tools | `backend/app/agent/` | The tool loop, the three tools, the system prompt, history for the model, the caps |
| `GeminiLlmClient` | `backend/app/agent/gemini_client.py` | The only code that knows the Gemini SDK |
| `DummyJsonCatalog` + `product_filter` | `backend/app/catalog/` | The only code that knows DummyJSON; price, rating, sort and limit |
| Contracts | `backend/app/contracts/` | Interfaces (`typing.Protocol`), schemas, errors, and the shared keyword rule |
| Fakes | `backend/app/testing/` | A fixture catalog, an in-memory repository and deterministic models, for tests and e2e |
| UI | `frontend/src/` | Pages, chat list, messages, carousels and cards; all HTTP in `src/api/client.ts`, all server data through TanStack Query |
| Shared types | `frontend/src/api/types.gen.ts` | Generated from the backend's OpenAPI (`npm run gen:types`), so the two sides can't drift apart |

### One message, step by step

1. The UI posts the message to `POST /api/chats/{id}/messages`.
2. `ChatService` takes the chat's lock (a second send to the same chat waits), then saves the
   user message and an empty `pending` reply in **one** transaction.
3. The agent sends the recent history, the system prompt (with the real category list) and
   three tools to the model.
4. The model calls `declare_requests`: one entry per thing the user asks for, with a hard limit
   (`max_price`, `min_rating`) only for an exact value the user requires. Then it calls
   `search_products` once or more, each for a declared request. Searches in one response run
   at the same time (`asyncio.gather`). The server validates the arguments, applies the
   request's declared limits, queries DummyJSON, and gives each search an id (`s1`, `s2`, …).
5. The model sees the results, then calls `show_results` with groups that each name a
   `search_id` (and optionally which of its products to show).
6. The server builds every card only from that search's results, with real API data. A
   declared request without a match group gets an empty "No matches" group.
7. The reply is saved as `completed` (or `failed` with an error code), with a snapshot of its
   product groups.
8. The UI shows the text and the groups. A refresh reloads the chat from `/chat/:id`.

---

## Key decisions and alternatives

| Decision | Why (tied to the task) |
|---|---|
| Tool calling with our own loop | The model sees every search result, can search again when nothing fits, handles several requests in one message, and makes no call for off-topic messages. Our code stays in control of what runs |
| The model returns ids, the server builds cards | Cards can't show invented products or prices |
| Python + FastAPI + Pydantic | One model gives request validation, tool-argument checks, API docs and the TypeScript types |
| Async everywhere | The server mostly waits on the model and DummyJSON; the searches of one message run at the same time |
| SQLite + SQLAlchemy async + Alembic | Local with no setup, real transactions, and migrations that keep old chats |
| Chat id in the URL, no browser storage | A refresh reopens the same chat; nothing is lost when browser data is cleared |
| A model behind an `LlmClient` interface | Another provider is one new class; tests use fakes and spend no quota |

**Alternatives considered**

| Alternative | When it would win | Why not here |
|---|---|---|
| **Structured "search plan"** (one model call returns JSON, then fixed code searches) | Very predictable, simple pipelines | The plan is made before any search runs, so the model can't react to what a search returned. DummyJSON's keyword search for "headphones" returns only one product (AirPods Max, $549.99), so "headphones under $100" would find nothing. With tool calling the model sees the result and searches the `mobile-accessories` category instead. We kept the plan's strengths as guardrails: typed arguments, a category enum, call caps, server-side id checks |
| **Next.js full-stack** | One codebase, server rendering, deploy to Vercel | It mixes UI and agent orchestration. In FastAPI one Pydantic model drives validation, tool schemas, API docs and the generated TS types |
| **Frontend-only** (the browser calls the model and DummyJSON) | Throwaway demos | The API key would ship to the browser, and chats would live in browser storage that can be cleared or fill up |
| **Embeddings / RAG over a copied catalog** | Large catalogs, fuzzy meaning | The task says to query the catalog API. A copy goes out of date, price limits still need code, and the model already maps words to categories |
| **LangChain / Vercel AI SDK** | Many tools, agents and memory strategies | We need control inside the loop (id checks, caps, parallel search); a hidden loop is harder to see and test |
| **PostgreSQL in Docker** | Many users, production | The app only needs to run locally, and the reviewer shouldn't need Docker. SQLAlchemy + Alembic keep a later move small |
| **Browser storage** (localStorage / IndexedDB) | Browser-only apps | The server needs the history for every model call anyway; browser storage holds about 5 MB and the user can clear it |

---

## Retrieval

### From request to query

The model declares the requests of the message (see "How answers stay reliable"), then calls
`search_products(request_id, related, keywords, category, max_price, min_rating, sort_by)`:

| Argument | Rule |
|---|---|
| `request_id` | Required: the declared request this search serves |
| `keywords` | 1–5 synonyms for one kind of product, matched with **OR**, e.g. `["headphones", "earphones", "earbuds"]`; each 1–40 characters |
| `category` | Must be a real category slug (a JSON-schema enum built from `/products/category-list`, cached for an hour) |
| `max_price`, `min_rating` | Inclusive. A normal search uses the stricter of these and the request's declared limits |
| `related` | `true` = options outside the request (over budget, or an attribute not confirmed): the request's limits are not applied, and the groups are shown as "related" |
| `sort_by` | `relevance`, `price_asc`, `price_desc` or `rating_desc` |

A search needs keywords, a category or a sort. Pydantic validates the arguments; bad ones go
back to the model as an error it can fix and never reach DummyJSON.

### Endpoints and parameters

| Case | Endpoint |
|---|---|
| category (with or without keywords) | `GET /products/category/{slug}`: every product of it |
| keywords only | `GET /products/search?q=<keyword>`, one request per keyword, all at the same time; merged in first-seen order and deduped |
| neither (e.g. "the cheapest things") | `GET /products` |
| category list | `GET /products/category-list` |

Every product request sends `limit=0` (all matches) and `select=` (only the card fields and the
tags). DummyJSON has no price or rating filter, so our code applies price, rating, sort and
dedupe, counts the matches, and only then keeps the first 30. Filtering one page instead would
silently drop valid products.

### A category defines the candidates; keywords only rank

DummyJSON's keyword search only finds products whose own text contains the word: even
"headphones", "earphones" and "earbuds" together miss "Apple Airpods". So the prompt tells the
model to prefer a category. A category search returns **every** product of that category
within the limits. Keywords never remove one: products that mention a keyword (a word of 3+
letters, or its singular/plural form, in the title, description, brand or tags) come first,
then the rest. The model sees each product's tags and a `keyword_match` flag, and must choose
explicitly with `product_ids` (`[]` when nothing fits). The rule lives in
`backend/app/contracts/keywords.py`, shared by the real and the fake catalog.

### Vague, out-of-catalog and multiple requests

- **Vague** ("something cheap and cool"): the model makes one reasonable assumption, declares
  one request with **no** hard limit ("cheap" is soft wording), searches a fitting category
  sorted by price, says what it assumed, and asks one follow-up question.
- **Out of catalog** ("a flight to Tokyo"): the prompt holds the real category list, so the
  model can tell what the store sells (it has `vehicle` and `motorcycle`, so "a car" is in
  scope; a flight is not). It declares nothing, makes no search, and answers with text that
  names real categories.
- **Multiple requests** ("a smartphone under $300 and sneakers under $100"): two declared
  requests, each with its own limit; one search per request, run at the same time; one group
  per request.

### Why cards can't show invented products

`show_results` names a `search_id` per group, and optionally a subset of that search's ids. The
server builds every card from that search's real results, in the search's order. Ids from
another search, or invented ones, are dropped. An unknown `search_id`, or a group whose ids are
all unknown, gets one error back so the model can correct itself; a second bad call ends the
reply without products. Each group also stores the real arguments of its search and the
declared limits of its request.

---

## How answers stay reliable

The rule: **hard rules are enforced by code; understanding the user's language is the model's
judgment; judgment is measured by evals over several runs.**

### Three kinds of requirements

| Kind | Examples | Who decides | Enforced by code? |
|---|---|---|---|
| **Hard limit**: an exact highest price or lowest rating the user requires | "under $1000", "no more than 80 dollars", "rated 4 stars or more" | The model declares it as a number | **Yes**, on that request's matches, for that turn |
| **Product type** | "a phone", "sneakers", "headphones" | The model picks the category, keywords and products | No |
| **Attribute or preference** | a color, a brand, "cool" | Keywords may rank; a product is a match only if its data states the attribute | No |

Soft wording ("around $1000", "cheap") is never a hard limit; the model sorts instead. "No
limit" means none. A price in another currency is not converted.

### What code guarantees, per turn

- **Declared hard limits.** The requests are declared once per message and can't change in
  that turn. Every normal search gets its request's limits (the stricter of declared and
  given), so no later search can loosen them. No code reads limit words from the user's text.
- **Match vs related groups.** Options outside a request come from a `related` search. Their
  groups are always "related" and appear after the matches, under **"Other options you might
  consider"**; never as matches.

  ![No matches plus related options](docs/images/no-matches-related.png)
- **Honest "No matches".** Every declared request gets a match group. If the model shows none
  for it, the server adds an empty one ("No matches found").
- **Accurate search feedback.** An empty category search under the declared limits proves that
  nothing in the category fits; its result says so and names the valid next steps (show "No
  matches", or one related search without the limits).
- **The ending at the step limit.** At most 6 model calls and 6 searches per message; a
  repeated search returns the earlier result and still counts. At a cap the server ends the
  turn itself, **never with products**: "No matches" groups only when every request is proven
  empty (a category search with exactly its declared limits found nothing), otherwise "I
  couldn't finish this search. Please try narrowing your request."

### What the model decides

The product type, whether a product has an attribute, and whether a message **refines** the
previous request ("up to $1500 then") or **starts a new one**. Limits never carry over in code:
a refinement keeps a limit only because the model declares it again. The history shows each
earlier group with its limits, e.g. `[shown: Smartphones under $300 (max $300) → 121 ($199.99), …]`.

### Measured pass rates

Each eval case runs `EVAL_REPEATS` times. **Hard** checks cover only what code guarantees (no
invented ids, groups only after a declaration, matches within declared limits, every declared
request has a match group, group limits from a declared request, non-empty groups from a real
search) and must pass in **every**
run. **Judgment** checks (declared limits, required and forbidden products, refinements) must
pass in 2 of 3 runs.

Results with `gemini-3.5-flash-lite`, 2026-12-01. The first column is before the accurate
search feedback and the cap ending were added; the second is the current code (the three
cases that change touches got 3 runs each, the rest 1 run as a regression check).

| Case | Before (3 runs) | Current code |
|---|---|---|
| vague, out-of-catalog, phone-and-sneakers, headphones-under-100, headphones-under-600, rated-4-or-more, sneakers-under-100, samsung-phones-under-600, cant-go-over-300, mt-new-request, mt-raise-limit, mt-no-limit, mt-only-samsung, mt-silver | PASS, every check 3/3 | PASS (1 run) |
| laptop-under-1000 | PASS | PASS, 3/3 |
| laptop-around-1000 | PASS (laptops up to $1,200 as matches 2/3) | PASS, 3/3 |
| budget-a-grand ("my budget for a laptop is a grand") | **FAIL**: searched until the step cap, no "No matches" group 0/3 | **PASS**, 3/3 |
| follow-up-cheaper ("cheaper ones") | PASS (only cheaper phones 2/3) | **FAIL**: two phones at exactly the earlier cheapest price (0/1) |
| silver-phone | **FAIL**: no non-silver phone as a match 1/3 | **FAIL** (0/1) |
| **Total** | **17/19**, every hard check in all 57 runs | **17/19**, every hard check passed |

---

## Conversation state

**Where.** In a SQLite file on the server (`backend/data/chat.db`) with two tables, `chats` and
`messages`. Each reply stores a snapshot of its product groups, so an old chat looks the same
even if the catalog changes; older snapshots still load. The browser stores nothing.

**Why.** The server needs the history for every model call anyway, so it is the single source
of truth. SQLite needs no setup and has real transactions; Alembic migrations keep old chats
when the schema changes.

**One transaction per exchange.** The user message and its empty `pending` reply are saved
together: both rows exist, or neither. A reply ends `completed` or `failed` (with an error
code and a **Retry** button). A retry reuses the same two messages.

**A lock per chat.** `ChatService` keeps an `asyncio.Lock` per chat. A second send to the same
chat (a second tab, a double click) waits; its history then includes the first reply, so two
replies never interleave. Sends to different chats don't wait for each other.

**A reply never stays "Searching…".** The service knows which replies are being made right now.
When a chat is read, a `pending` reply that is not being made reads as `failed` with code
`interrupted`, with Retry. This happens under the chat's lock, so a read can't overwrite a
reply that is being completed.

| Storage is… | What happens |
|---|---|
| **Full** when the message is sent | SQLite reports "database or disk is full" → `507 storage_full`. Nothing is saved. The UI shows a banner and keeps the typed text |
| **Full** while the reply is being made | `507 storage_full`. The server tries once to save the reply as `failed`; if that fails too, the next read shows it as `interrupted`. Either way Retry works once there is space |
| **Corrupted** | At startup the file header and `PRAGMA quick_check` are checked. A bad file is renamed to `chat.db.corrupt-<UTC time>` (never deleted), a fresh database is created, and the UI shows a banner naming the backup. A single unreadable row is skipped and logged |
| **Cleared** mid-conversation | Clearing browser data loses nothing. If the database file is deleted, a fresh one is created on the next start; an old chat URL then returns 404, and the UI says "This chat no longer exists" |
| Server stopped mid-reply | At startup every `pending` reply becomes `failed` (`interrupted`) |
| Model rate-limited | `429 rate_limited`: "The assistant is busy right now. Please try again in a minute." The reply is saved as `failed` and can be retried |

---

## Testing

Default runs use **no network and no real model**: respx serves recorded DummyJSON responses,
fakes stand in for Gemini, and MSW mocks the API in the frontend unit tests.

| Suite | Tests | What it verifies | Regressions it would catch |
|---|---|---|---|
| `backend/tests/contracts` | 160 | Rules every implementation must follow, run against the fakes and the real classes: keyword merge order, category ranking, the keyword rule, limits and counts; settings; schemas (old snapshots load); error → HTTP mapping; the committed `openapi.json` | An implementation breaking an interface rule; an API change that silently breaks the generated TS types |
| `backend/tests/chat` | 117 | SQLite repository; one transaction per exchange; startup recovery (garbage file, damaged pages, stale WAL, deleted file); `ChatService` lock, retry rules, storage errors at every step, interrupted replies; all endpoints and status codes | Lost or duplicated messages, a half-written exchange, a reply stuck in `pending`, interleaved replies |
| `backend/tests/catalog` | 135 | `DummyJsonCatalog` on recorded responses: concurrent keyword requests, ranking inside a category, `limit=0` + `select`, price boundaries, rating, sorts, dedupe, the 30 limit, category cache, every HTTP failure → `catalog_unavailable` | Filtering only one page, a hidden cap, an off-by-one on "under $X", keywords hiding a product, an `httpx` error leaking out |
| `backend/tests/agent` | 228 | The tool loop with a scripted model: declared limits (enforced, frozen, never carried to the next turn), related groups, the automatic "No matches", search hints, the cap ending, id checks, the repeated-search guard, history lines, prompt hygiene (no eval text or product name in the prompt); the Gemini adapter; retrieval regressions on recorded data | A match over a declared limit, invented products reaching the UI, a "No matches" a search didn't prove, a 429 turning into a 500 |
| `backend/tests/evals` (default run) | 36 | Each eval check fed a good reply and broken ones; the pass rule | An eval that passes while the feature is broken |
| `backend/tests/integration` | 22 | The real classes together (SQLite, tool loop, DummyJSON over respx, scripted model) through HTTP: the core flow, refresh and restart, all 9 phones ≤ $300, a real "disk full" inside SQLite, two sends to one chat | Wiring mistakes between parts that each pass alone |
| `frontend` (Vitest + RTL + MSW) | 54 | Cards, carousel arrows, "View all" and its reset, related groups, empty groups, every error code, optimistic send and retry, chat list, 404 handling, storage notice | The UI dropping a field, a retry sending the wrong id, a grid that never resets |
| `frontend/e2e` (Playwright) | 15 | Real browser + real backend (fake model and catalog, temp database): cards, reload, chat list, reopen and follow up, a text-only reply with no cards (the fake model's rule for "flight"; the real out-of-catalog handling is covered by the evals only), carousel and grid, equal card heights, "No matches found", related groups, one vertical scrollbar at desktop and mobile sizes | Layout breaks jsdom can't see; a break anywhere between the browser and the database |
| Evals (`pytest -m eval`) | 19 cases × `EVAL_REPEATS` | Real Gemini + live DummyJSON: the assignment scenarios, price phrasings ("a grand", "can't go over 300 bucks", "around $1000"), attribute honesty, and second turns that refine or replace a request | A prompt or model change that makes answers worse, as pass rates |

**What the tests don't cover**
- Live DummyJSON in the default runs: if its data changes, only the evals (and real use) notice.
- The real out-of-catalog handling in the default runs: the fake model answers "flight" with
  text only by rule, so only the `out-of-catalog` eval checks the real prompt and model.
- Model quality beyond the 19 eval cases; 3 runs can miss a rare failure.
- The reply **text**: the evals check what is shown, not the wording (except two heuristics: a
  "?" in the vague reply, and no unsupported "silver" claim).
- A real full disk (it is simulated inside SQLite with `max_page_count`), and a database file
  deleted while the server runs.
- Several server processes, real touch devices, and browsers other than Chromium.

---

## Known limitations

- **The reply text is model text.** Code controls the cards, not the sentences. The prompt
  forbids prices that aren't on a card, but a reply once said "Here are our available laptops
  starting above that price:" over an empty group.
- **A misread message is enforced as read.** Code enforces the limits the model declared, not
  the ones the user meant, for that turn.
- **Attributes are matches only when the data states them.** DummyJSON rarely mentions colors,
  so "a silver phone" should give "No matches" plus related options. Without a declared limit
  the model still put every phone in a match group (silver-phone, 1/3 and 0/1 above).
- **Inside a category, the model decides what fits.** For "Samsung phones" it must leave out
  other brands; code forces an explicit choice, the evals measure it. Only regular plurals are
  matched ("knife"/"knives" is not).
- **Only price and rating are hard limits.** A brand stays judgment: some products have no
  brand, and names can be ambiguous.
- **At a cap, "couldn't finish" shows nothing**, even if some searches found products, because
  the model never chose which ones fit.
- **No streaming**; the user sees "Searching…" until the reply is ready. **Free-tier rate
  limits** can make the user wait and retry.
- **Bigger tool results:** a category search sends the whole price-filtered category (at most
  30 products, about 2,400 tokens).
- **One server process:** the per-chat lock and the in-progress set live in memory. While a send
  runs in a chat, an older stuck reply there shows "Searching…" until it ends.
- **The carousel moves only with its arrows** (no swipe). Product images come from
  `cdn.dummyjson.com`; if it is down, cards show "No image".

**With another week:** stream the reply; retry 429s with backoff; fix the two failing judgment
cases in the prompt and tools and rerun the full suite at 3 runs per case; grow the eval set and
run it on a schedule against live DummyJSON; test more browsers and touch devices.

---

## Lessons learned

1. **Filtering inside a category hid relevant products.** Keywords used to filter a category
   search, so "sneakers under $100" lost Nike Baseball Cleats, whose text says "footwear,
   sports cleats". Now keywords only rank, and the model chooses from the whole category.
2. **Cut results only after filtering, and never silently.** A cap of 8 cards per group hid the
   9th phone under $300. Now all matches are fetched before filtering, a group is one search
   with up to 30 cards, and the model is told when a search was truncated.
3. **Accurate tool feedback beats more prompt rules.** Every empty search used to say "try
   other keywords", so the model kept searching until the step cap. A result that says what an
   empty search proves ended the loop (budget-a-grand: 0/3 → 3/3).
4. **Measure model judgment as a rate, and keep it apart from code guarantees.** One-run evals
   with only strict checks blamed the code for model variance. Hard checks now pass in every
   run; judgment checks are pass rates.

---

## Project structure

```
.
├── backend/
│   ├── app/
│   │   ├── api/           routes and dependencies
│   │   ├── services/      ChatService (message lifecycle, per-chat lock)
│   │   ├── persistence/   SQLite repository, startup checks, models
│   │   ├── agent/         tool loop, tools, prompt, history, Gemini client
│   │   ├── catalog/       DummyJSON client and filtering
│   │   ├── contracts/     interfaces, schemas, errors, keyword rule
│   │   ├── testing/       fakes and the product fixture
│   │   ├── wiring.py      composition root
│   │   └── main.py        FastAPI app
│   ├── alembic/           migrations
│   ├── tests/             contracts, chat, catalog, agent, integration, evals
│   └── openapi.json       committed API schema
├── frontend/
│   ├── src/               api client and generated types, hooks, components, pages, mocks
│   └── e2e/               Playwright tests
├── docs/
│   ├── decisions.md       design decisions and the alternatives considered
│   └── images/            screenshots and the architecture diagram
├── .env.example           every setting, with a one-line explanation
└── README.md
```
