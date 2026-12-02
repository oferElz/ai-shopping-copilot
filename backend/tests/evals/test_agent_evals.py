"""Real-model evals: real Gemini + real DummyJSON. Never part of the default run:

    uv run pytest -m eval -s

Skipped when GEMINI_API_KEY is missing or blank. Each case runs EVAL_REPEATS times (default
3). HARD checks (guaranteed by our code) must pass in every run; JUDGMENT checks (how the model
read the message) must pass in at least 2 of 3 runs. The cases and their checks are in
`cases.py`, the hard rules in `checks.py`, the pass rule and the tables in `results.py`.

A pause of EVAL_DELAY_SECONDS (default 20 s) between runs keeps the run under the free-tier
rate limit. A rate-limited or unavailable model gets one retry after a longer pause; a second
429 stops the whole eval run (the free-tier quota is used up) and prints what ran.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from app.agent.gemini_client import GeminiLlmClient
from app.agent.shopping_agent import ToolLoopShoppingAgent
from app.catalog import DummyJsonCatalog
from app.config import Settings, get_settings
from app.contracts.errors import AppError
from app.contracts.protocols import ProductCatalog
from tests.evals.cases import CASES, EvalCase
from tests.evals.checks import CatalogChanged, Outcome, RecordingCatalog, check_hard_rules
from tests.evals.results import RESULTS, CaseRuns

pytestmark = [
    pytest.mark.eval,
    pytest.mark.skipif(
        get_settings().gemini_api_key is None,
        reason="GEMINI_API_KEY is missing or blank; real-model evals are skipped",
    ),
]

RETRY_PAUSE_SECONDS = 60.0
RETRIED_CODES = {"rate_limited", "llm_unavailable"}

_runs_started = 0


@pytest.fixture
def eval_settings() -> Settings:
    return get_settings().model_copy(
        update={"llm_provider": "gemini", "catalog_provider": "dummyjson"}
    )


@pytest.fixture
async def real_catalog(eval_settings: Settings) -> AsyncIterator[ProductCatalog]:
    async with httpx.AsyncClient(timeout=eval_settings.http_timeout_seconds) as http:
        yield DummyJsonCatalog(http, eval_settings)


async def _pause(settings: Settings) -> None:
    global _runs_started
    if _runs_started:
        await asyncio.sleep(settings.eval_delay_seconds)  # free-tier rate limits
    _runs_started += 1


async def run_once(case: EvalCase, catalog: ProductCatalog, settings: Settings) -> Outcome:
    history = await case.history(catalog) if case.history else []
    recorded = RecordingCatalog(catalog)
    llm = GeminiLlmClient(settings)
    try:
        agent = ToolLoopShoppingAgent(llm, recorded, settings)
        reply = await agent.respond(history=history, user_text=case.user_text)
    finally:
        await llm.aclose()
    outcome = Outcome(reply=reply, recorded=recorded, catalog=catalog, history=history)
    check_hard_rules(outcome)
    await case.check(outcome)
    return outcome


def _print_run(case: EvalCase, run: int, outcome: Outcome) -> None:
    print(f"\n[{case.name} #{run}] {case.user_text!r}\n  reply: {outcome.reply.content!r}")
    for call in outcome.reply.tool_calls:
        print(f"  {call.name}({call.arguments})")
    for group in outcome.reply.groups:
        products = [p.id for p in group.products] or "no matches"
        print(f"  {group.kind} group {group.label!r} {group.request_limits}: {products}")
    for failure in outcome.failures:
        print(f"  FAILED {failure}")


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
async def test_agent_eval(
    case: EvalCase, real_catalog: ProductCatalog, eval_settings: Settings
) -> None:
    runs = CaseRuns(case.name, case.user_text)
    RESULTS.append(runs)
    for run in range(1, eval_settings.eval_repeats + 1):
        await _pause(eval_settings)
        for attempt in (1, 2):
            try:
                outcome = await run_once(case, real_catalog, eval_settings)
            except AppError as exc:
                if exc.code in RETRIED_CODES and attempt == 1:
                    print(f"\n[{case.name} #{run}] {exc.code}; retrying once")
                    await asyncio.sleep(RETRY_PAUSE_SECONDS)
                    continue
                runs.add_error(f"run {run}: {exc.code}")
                if exc.code == "rate_limited":
                    pytest.exit(
                        "Rate-limited twice in a row: the free-tier quota is probably used up. "
                        "Stopping; the results so far are printed below.",
                        returncode=1,
                    )
                break
            except CatalogChanged as exc:
                runs.add_error(f"run {run}: {exc}")
                break
            runs.add_run(outcome.results)
            _print_run(case, run, outcome)
            break

    assert runs.verdict == "PASS", runs.summary()
