"""Search hints and the cap ending, which keep the model from searching until the step cap.

Hints: an empty search's result says what it proves (an empty category search under the
request's declared limits proves "No matches"; a related search with limits as strict as the
request's can't find options outside them).
Cap ending: at the step or search cap the server ends the turn itself, with "No matches" groups
only when every declared request is proven empty.

Every script declares explicitly, so each test shows exactly what the model sent.
"""

from typing import Any

import pytest

from app.agent.shopping_agent import ToolLoopShoppingAgent
from app.agent.tools import (
    CAP_NO_MATCHES,
    CAP_NOT_FINISHED,
    EMPTY_CATEGORY_HINT,
    NO_MATCH_HINT,
    RELATED_NOTE,
    STRICTER_CATEGORY_HINT,
)
from app.config import Settings
from app.contracts.schemas import AgentReply, LlmResponse, ProductGroup, RequestLimits
from app.testing.fakes import FakeCatalog, ScriptedLlmClient
from tests.agent.helpers import call, declare_call, show

# Fixture: laptops 78 ($1,999.99, 3.65), 80 ($1,399.99, 4.98), 81 ($1,099.99, 2.86);
# smartphones 123 ($1,099.99, 4.12), 128 ($149.99, 4.2), 132 ($499.99, 4.4).
LAPTOPS = "laptops"
PHONES = "smartphones"


def agent_for(
    responses: list[LlmResponse], catalog: FakeCatalog, settings: Settings
) -> tuple[ToolLoopShoppingAgent, ScriptedLlmClient]:
    llm = ScriptedLlmClient(responses)
    return ToolLoopShoppingAgent(llm, catalog, settings), llm


def capped(settings: Settings, *, steps: int = 6, searches: int = 6) -> Settings:
    return settings.model_copy(update={"agent_max_steps": steps, "agent_max_searches": searches})


def results_at(llm: ScriptedLlmClient, call_index: int) -> list[dict[str, Any]]:
    """Every tool result content the model saw at call `call_index`, in call order."""
    last = llm.calls[call_index].messages[-1]
    assert last.role == "tool"
    return [r.content for r in last.tool_results]


def r(request_id: str, label: str, **limits: float) -> dict[str, Any]:
    return {"id": request_id, "label": label, **limits}


def both(*calls: Any) -> LlmResponse:
    return LlmResponse(tool_calls=list(calls))


def find(**arguments: Any) -> LlmResponse:
    return LlmResponse(tool_calls=[call("search_products", **arguments)])


async def search_result(
    declared: dict[str, Any], catalog: FakeCatalog, settings: Settings, **arguments: Any
) -> dict[str, Any]:
    """The result the model sees for one search of request r1, declared as given."""
    agent, llm = agent_for(
        [
            both(declare_call(declared), call("search_products", request_id="r1", **arguments)),
            show("Done."),
        ],
        catalog,
        settings,
    )
    await agent.respond(history=[], user_text="anything")
    _, result = results_at(llm, 1)
    return result


# ---------- the hint of an empty normal search ----------
async def test_empty_category_search_under_the_declared_limits_says_no_matches_is_valid(
    catalog: FakeCatalog, settings: Settings
) -> None:
    result = await search_result(
        r("r1", "Laptops", max_price=1000), catalog, settings, category=LAPTOPS
    )

    assert result["total_matches"] == 0
    assert result["hint"] == EMPTY_CATEGORY_HINT.format(category=LAPTOPS, declared="max_price 1000")
    assert "show_results" in result["hint"]
    assert "No matches found" in result["hint"]
    assert "at most one related search" in result["hint"]
    assert "Try other keywords" not in result["hint"]


async def test_empty_category_search_with_keywords_gets_the_same_hint(
    catalog: FakeCatalog, settings: Settings
) -> None:
    # Inside a category keywords only rank, so the category is still proven empty.
    result = await search_result(
        r("r1", "Laptops", max_price=1000),
        catalog,
        settings,
        category=LAPTOPS,
        keywords=["laptop", "notebook"],
    )

    assert result["hint"] == EMPTY_CATEGORY_HINT.format(category=LAPTOPS, declared="max_price 1000")


async def test_empty_category_search_under_a_declared_rating_names_the_rating(
    catalog: FakeCatalog, settings: Settings
) -> None:
    result = await search_result(
        r("r1", "Phones", max_price=1000, min_rating=4.5), catalog, settings, category=PHONES
    )

    assert result["hint"] == EMPTY_CATEGORY_HINT.format(
        category=PHONES, declared="max_price 1000, min_rating 4.5"
    )


async def test_a_search_limit_looser_than_the_declared_one_still_runs_with_the_declared_limits(
    catalog: FakeCatalog, settings: Settings
) -> None:
    # The effective limit is the declared one, so the category is proven empty for it.
    result = await search_result(
        r("r1", "Laptops", max_price=1000), catalog, settings, category=LAPTOPS, max_price=5000
    )

    assert result["limits_applied"] == {"max_price": 1000.0, "min_rating": None}
    assert result["hint"] == EMPTY_CATEGORY_HINT.format(category=LAPTOPS, declared="max_price 1000")


async def test_empty_category_search_with_stricter_limits_of_its_own_says_only_that(
    catalog: FakeCatalog, settings: Settings
) -> None:
    result = await search_result(
        r("r1", "Laptops", max_price=1500), catalog, settings, category=LAPTOPS, max_price=1000
    )

    assert result["total_matches"] == 0
    assert result["hint"] == STRICTER_CATEGORY_HINT.format(
        category=LAPTOPS, applied="max_price 1000", declared="max_price 1500"
    )
    assert "No matches found" not in result["hint"]


async def test_stricter_rating_of_its_own_gets_the_stricter_hint(
    catalog: FakeCatalog, settings: Settings
) -> None:
    result = await search_result(
        r("r1", "Laptops", max_price=1500), catalog, settings, category=LAPTOPS, min_rating=5
    )

    assert result["hint"] == STRICTER_CATEGORY_HINT.format(
        category=LAPTOPS, applied="max_price 1500, min_rating 5", declared="max_price 1500"
    )


async def test_empty_keyword_only_search_keeps_the_try_other_keywords_hint(
    catalog: FakeCatalog, settings: Settings
) -> None:
    result = await search_result(
        r("r1", "Laptops", max_price=1000), catalog, settings, keywords=["laptop", "notebook"]
    )

    assert result["total_matches"] == 0
    assert result["hint"] == NO_MATCH_HINT


async def test_a_search_with_results_has_no_hint(catalog: FakeCatalog, settings: Settings) -> None:
    result = await search_result(
        r("r1", "Laptops", max_price=1500), catalog, settings, category=LAPTOPS
    )

    assert result["total_matches"] == 2
    assert "hint" not in result


# ---------- related searches with limits as strict as the request's ----------
@pytest.mark.parametrize(
    ("declared", "own", "strict"),
    [
        ({"max_price": 1000}, {"max_price": 1000}, "max_price 1000"),
        ({"max_price": 1000}, {"max_price": 900}, "max_price 900"),
        ({"min_rating": 4}, {"min_rating": 4.5}, "min_rating 4.5"),
        ({"max_price": 1000, "min_rating": 4}, {"max_price": 800}, "max_price 800"),
    ],
)
async def test_related_search_as_strict_as_the_request_gets_a_note_and_still_runs(
    declared: dict[str, float],
    own: dict[str, float],
    strict: str,
    catalog: FakeCatalog,
    settings: Settings,
) -> None:
    result = await search_result(
        r("r1", "Laptops", **declared), catalog, settings, category=LAPTOPS, related=True, **own
    )

    assert "error" not in result  # not rejected: it runs
    assert len(catalog.search_calls) == 1
    assert result["related"] is True
    assert result["note_related"] == RELATED_NOTE
    note = result["note_limits"]
    assert f"({strict}; declared: " in note
    assert "can't find options outside the request's limits" in note


@pytest.mark.parametrize(
    ("declared", "own"),
    [
        ({"max_price": 1000}, {}),
        ({"max_price": 1000}, {"max_price": 1500}),
        ({}, {"max_price": 500}),
        ({"min_rating": 4}, {"min_rating": 3}),
        ({"max_price": 1000}, {"min_rating": 4}),
    ],
)
async def test_related_search_outside_the_request_limits_has_no_note(
    declared: dict[str, float],
    own: dict[str, float],
    catalog: FakeCatalog,
    settings: Settings,
) -> None:
    result = await search_result(
        r("r1", "Laptops", **declared), catalog, settings, category=LAPTOPS, related=True, **own
    )

    assert "note_limits" not in result


async def test_empty_related_search_keeps_the_general_hint(
    catalog: FakeCatalog, settings: Settings
) -> None:
    result = await search_result(
        r("r1", "Laptops", max_price=1000),
        catalog,
        settings,
        category=LAPTOPS,
        related=True,
        max_price=1000,
    )

    assert result["total_matches"] == 0
    assert result["hint"] == NO_MATCH_HINT
    assert "note_limits" in result


# ---------- the cap ending ----------
def no_matches(label: str, **limits: float) -> ProductGroup:
    """The automatic "No matches found" group of a declared request."""
    return ProductGroup(
        label=label, products=[], kind="match", request_limits=RequestLimits(**limits)
    )


def assert_no_products(reply: AgentReply) -> None:
    assert all(not group.products for group in reply.groups)


async def test_step_cap_with_every_request_proven_empty_shows_no_matches(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000)),
                call("search_products", request_id="r1", category=LAPTOPS),
            ),
            find(request_id="r1", keywords=["laptop", "notebook"]),
            find(request_id="r1", category=LAPTOPS, keywords=["ultrabook"]),
        ],
        catalog,
        capped(settings, steps=3),
    )

    reply = await agent.respond(history=[], user_text="a laptop")

    assert len(llm.calls) == 3
    assert reply.content == CAP_NO_MATCHES
    assert reply.groups == [no_matches("Laptops", max_price=1000)]


async def test_two_requests_both_proven_empty_get_one_no_matches_group_each(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(
                    r("r1", "Laptops", max_price=1000),
                    r("r2", "Phones", max_price=1000, min_rating=4.5),
                ),
                call("search_products", request_id="r1", category=LAPTOPS),
                call("search_products", request_id="r2", category=PHONES),
            ),
            find(request_id="r1", keywords=["laptop"]),
        ],
        catalog,
        capped(settings, steps=2),
    )

    reply = await agent.respond(history=[], user_text="a laptop and a phone")

    assert reply.content == CAP_NO_MATCHES
    assert reply.groups == [
        no_matches("Laptops", max_price=1000),
        no_matches("Phones", max_price=1000, min_rating=4.5),
    ]


async def test_one_request_empty_and_one_with_products_ends_unfinished_without_groups(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000), r("r2", "Phones", max_price=300)),
                call("search_products", request_id="r1", category=LAPTOPS),
                call("search_products", request_id="r2", category=PHONES),
            ),
            find(request_id="r1", keywords=["laptop"]),
        ],
        catalog,
        capped(settings, steps=2),
    )

    reply = await agent.respond(history=[], user_text="a laptop and a phone")

    assert reply.content == CAP_NOT_FINISHED
    assert reply.groups == []  # the phone found at $149.99 is never added at the cap


async def test_an_empty_category_search_does_not_prove_empty_when_another_search_found_products(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Devices", max_price=1000)),
                call("search_products", request_id="r1", category=LAPTOPS),
            ),
            find(request_id="r1", keywords=["phone", "smartphone"]),
        ],
        catalog,
        capped(settings, steps=2),
    )

    reply = await agent.respond(history=[], user_text="a device")

    assert reply.content == CAP_NOT_FINISHED
    assert reply.groups == []


async def test_a_request_with_only_an_empty_keyword_search_is_not_proven_empty(
    catalog: FakeCatalog, settings: Settings
) -> None:
    # A keyword search only finds products whose text uses the words: it may miss some.
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000)),
                call("search_products", request_id="r1", keywords=["laptop", "notebook"]),
            ),
            find(request_id="r1", keywords=["ultrabook"]),
        ],
        catalog,
        capped(settings, steps=2),
    )

    reply = await agent.respond(history=[], user_text="a laptop")

    assert results_at(llm, 1)[1]["total_matches"] == 0
    assert reply.content == CAP_NOT_FINISHED
    assert reply.groups == []


async def test_a_request_with_only_an_empty_stricter_search_is_not_proven_empty(
    catalog: FakeCatalog, settings: Settings
) -> None:
    # $1,399.99 fits the declared $1,500; only the search's own $1,000 found nothing.
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1500)),
                call("search_products", request_id="r1", category=LAPTOPS, max_price=1000),
            ),
            find(request_id="r1", category=LAPTOPS, max_price=1000, keywords=["laptop"]),
        ],
        catalog,
        capped(settings, steps=2),
    )

    reply = await agent.respond(history=[], user_text="a laptop")

    assert results_at(llm, 1)[1]["total_matches"] == 0
    assert reply.content == CAP_NOT_FINISHED
    assert reply.groups == []


async def test_only_related_searches_prove_nothing(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000)),
                call(
                    "search_products",
                    request_id="r1",
                    category=LAPTOPS,
                    related=True,
                    max_price=1000,
                ),
            ),
            find(request_id="r1", category=LAPTOPS, related=True, max_price=900),
        ],
        catalog,
        capped(settings, steps=2),
    )

    reply = await agent.respond(history=[], user_text="a laptop")

    assert reply.content == CAP_NOT_FINISHED
    assert reply.groups == []


async def test_cap_without_a_declaration_ends_unfinished_without_groups(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [find(request_id="r1", category=LAPTOPS), find(request_id="r1", category=LAPTOPS)],
        catalog,
        capped(settings, steps=2),
    )

    reply = await agent.respond(history=[], user_text="a laptop")

    assert results_at(llm, 1)[0]["error"]  # searched without declaring: rejected
    assert reply.content == CAP_NOT_FINISHED
    assert reply.groups == []


async def test_search_cap_with_every_request_proven_empty_shows_no_matches(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000)),
                call("search_products", request_id="r1", category=LAPTOPS),
                call("search_products", request_id="r1", category=LAPTOPS, keywords=["laptop"]),
                call("search_products", request_id="r1", keywords=["notebook"]),
            ),
        ],
        catalog,
        capped(settings, steps=6, searches=2),
    )

    reply = await agent.respond(history=[], user_text="a laptop")

    assert len(llm.calls) == 1
    assert len(catalog.search_calls) == 2
    assert reply.content == CAP_NO_MATCHES
    assert reply.groups == [no_matches("Laptops", max_price=1000)]


async def test_search_cap_with_products_found_ends_unfinished_without_products(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Phones")),
                call("search_products", request_id="r1", category=PHONES),
                call("search_products", request_id="r1", keywords=["phone"]),
                call("search_products", request_id="r1", keywords=["mobile"]),
            ),
        ],
        catalog,
        capped(settings, steps=6, searches=2),
    )

    reply = await agent.respond(history=[], user_text="a phone")

    assert reply.content == CAP_NOT_FINISHED
    assert reply.groups == []


# ---------- the budget-a-grand trace ----------
async def test_budget_a_grand_trace_ends_with_no_matches_not_the_apology(
    catalog: FakeCatalog, settings: Settings
) -> None:
    """A real model trace: declare max 1000, the laptops category is empty, then related
    searches that repeat max_price 1000, until the step cap (default settings: 6 steps)."""
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000)),
                call("search_products", request_id="r1", category=LAPTOPS),
            ),
            find(request_id="r1", category=LAPTOPS, related=True, max_price=1000),
            find(request_id="r1", keywords=["laptop", "notebook"], related=True, max_price=1000),
            find(request_id="r1", keywords=["computer"], related=True, max_price=1000),
            find(
                request_id="r1", category=LAPTOPS, related=True, max_price=1000, sort_by="price_asc"
            ),
            find(request_id="r1", category=LAPTOPS, keywords=["laptop"]),
        ],
        catalog,
        settings,
    )
    assert settings.agent_max_steps == 6

    reply = await agent.respond(history=[], user_text="a laptop")

    _, category = results_at(llm, 1)
    assert category["hint"] == EMPTY_CATEGORY_HINT.format(
        category=LAPTOPS, declared="max_price 1000"
    )
    [related] = results_at(llm, 2)
    assert related["total_matches"] == 0
    assert "(max_price 1000; declared: max_price 1000)" in related["note_limits"]
    assert len(llm.calls) == 6
    assert reply.content == CAP_NO_MATCHES
    assert reply.groups == [no_matches("Laptops", max_price=1000)]
    assert_no_products(reply)
