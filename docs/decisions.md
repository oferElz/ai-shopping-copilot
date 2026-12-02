# Decisions and alternatives

The full reasoning behind the README's Architecture, Retrieval and Conversation state
sections. Every choice is tied to the assignment, not to habit or familiarity.

## Main principle

Foundations must be right from the start; features can wait. Async, the contracts, the error
model and persistence are foundations: changing them later means rewriting. A feature can be
added later because the interfaces leave room for it.

## Architecture: chosen vs. alternatives

**Chosen:** React SPA + FastAPI backend + SQLite, with an LLM tool-calling loop we wrote ourselves.

| Alternative | When it would win | Why not for this task |
|---|---|---|
| Next.js full-stack (TypeScript) | One codebase, server rendering, deploy to Vercel | It mixes UI and agent orchestration, and its framework conventions hide the boundaries a reviewer wants to see. Zod could match Pydantic for validation, but in FastAPI one Pydantic model drives validation, tool schemas, API docs and the generated TS types. |
| Frontend-only app (browser calls the LLM and DummyJSON) | Throwaway demos | The API key would ship to the browser, and chats would depend on browser storage that can be cleared or fill up. |
| Structured "search plan" (one LLM call returns JSON, then fixed code searches) | Very predictable, simple pipelines | The plan is made before any search runs, so the model can't react to empty results. Real example: `GET /products/search?q=headphones` returns 1 product (Apple AirPods Max, $549.99), so "headphones under $100" finds nothing. With tool calling, the model sees that and can retry with the `mobile-accessories` category or explain honestly. We keep the plan approach's strengths as guardrails: typed arguments, category enum, call caps, server-side ID checks. |
| Embeddings / RAG over a copied catalog | Large catalogs, fuzzy meaning | The task says to query the catalog API. A copy goes out of date, price limits still need code, and the LLM already maps words to categories. |
| LangChain / Vercel AI SDK | Many tools, agents and memory strategies | We need control inside the loop (ID checks, caps, parallel search), and a framework-hidden loop makes that harder to see and test. |
| MCP server for the catalog | Exposing tools to AI clients you don't control | We own both sides in one process, so MCP adds a protocol layer with no benefit. The `ProductCatalog` interface allows an MCP version later. |
| PostgreSQL in Docker | Many users, concurrent writes, production | The task asks for a local app. The reviewer shouldn't need Docker. SQLAlchemy + Alembic keep the move to Postgres a config and migration change. |
| Browser localStorage / IndexedDB | Browser-only apps | The server needs the history for every LLM call anyway; localStorage holds about 5 MB and can be cleared by the user. |
| Redux | Large amounts of client-side state | Our data lives on the server; TanStack Query is built for server data. |

## Why async

The backend is I/O-bound: it waits on the LLM and the catalog. Async lets the agent run the
searches of a multi-request message at the same time (`asyncio.gather`); that helps even one user.
It also keeps streaming possible later. For SQLite, async is about **consistency, not speed**:
SQLite has a single writer, and `aiosqlite` runs it in a thread. One async style means no call
can block the event loop.

## Retrieval

- **Endpoints:**
  - `/products/search?q=` for keywords;
  - `/products/category/{slug}` for a category;
  - `/products` for "anything", sorted;
  - `/products/category-list` for the category slugs.
- **Parameters:** `limit=0` (all matches) and `select=` (only the card fields).
- **Filters:** price, rating, sorting, dedupe and the final limit run in our code
  (`app/catalog/product_filter.py`), because the API has no price or rating filter. We fetch
  all matches first: filtering one page would silently drop valid products.
- **Hard limits:** the model first calls `declare_requests`, one entry per thing the user asks
  for, with `max_price` / `min_rating` only for an exact value the user requires. Code applies
  those limits to every normal search of that request for the turn; they are never carried to
  the next turn.
- **Vague request** ("something cheap and cool"): the model makes one reasonable assumption,
  declares one request with no hard limit ("cheap" is soft wording), searches a fitting
  category sorted by price, says what it assumed, and asks one follow-up question.
- **Outside the catalog** ("a flight to Tokyo"): the prompt contains the real category list
  (it includes `vehicle` and `motorcycle`, so "a car" *is* in scope but a flight isn't). The
  model declares nothing, makes no search, and says what the store does sell.
- **Several requests in one message:** one declared request each, with its own limits; one
  search per request, run concurrently (`asyncio.gather`); the model's `show_results` call
  gives one labeled group per request.
- **No invented products:** each `show_results` group names a `search_id` and, optionally, a
  subset of that search's IDs. The server builds the cards only from that search's real
  results; IDs from anywhere else are dropped.

## Conversation state

- **Where:** SQLite on the server, with two tables (chats, messages). Each assistant message
  stores a product snapshot, so an old chat looks the same even if the catalog changes.
- **Why:** the server needs the history for each LLM call (one source of truth), and it has real
  transactions. The browser stores nothing: the chat ID is in the URL.
- **Disk full:** SQLite reports "disk full" → `507 storage_full`. The user message and the
  `pending` reply are saved in one transaction, so a full disk at send time saves neither; the
  UI keeps the typed text and shows a banner. If storage fails while the reply is being saved,
  the server tries to save the reply as `failed`, and it can be retried once there is space; a
  reply that is no longer in progress is shown as `interrupted`, with Retry.
- **Corrupted file:** detected at startup by checking the file header and running
  `PRAGMA quick_check`. The file is moved aside (`chat.db.corrupt-<UTC time>`, never deleted),
  a fresh database is created, and a banner explains it. A single unreadable row is skipped and
  logged instead of crashing the chat.
- **Cleared mid-conversation:** clearing browser data loses nothing. If the database file is
  deleted, a fresh one is created on the next start; an old chat URL returns 404, and the UI
  goes to the new-chat page with the notice "This chat no longer exists".
- **Server stopped mid-reply:** pending replies are marked `failed` (`interrupted`) at startup,
  and a `pending` reply that is not being made reads as `interrupted` when the chat is opened,
  so it shows a retry button instead of loading forever.

## Model choice

The model is configurable in `.env` (`GEMINI_MODEL`). The evals were run on
`gemini-3.5-flash-lite`, the default. If the model changes, run the eval suite again: the evals
measure the configured model, so a new model needs a new measurement. Model failures are fixed
in the prompt or the tool design, not by moving to a bigger model, which would hide design
problems.
