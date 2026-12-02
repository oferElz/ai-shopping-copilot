"""Declared requests: hard limits are declared by the model, scoped
to one turn, enforced by code; related searches and groups; the automatic "No matches" group.

Every script here declares explicitly (no `with_declaration`), so each test shows exactly
what the model sent.
"""

from typing import Any

import pytest

from app.agent.shopping_agent import ToolLoopShoppingAgent
from app.agent.tools import NOT_DECLARED, RELATED_NOTE
from app.config import Settings
from app.contracts.schemas import (
    AgentReply,
    LlmResponse,
    MessageOut,
    ProductGroup,
    RequestLimits,
    SearchFilters,
    SearchQuery,
)
from app.testing.fakes import FakeCatalog, ScriptedLlmClient
from tests.agent.helpers import call, declare, declare_call, search, show, text

PHONES = "smartphones"  # fixture: 123 ($1,099.99, 4.12), 128 ($149.99, 4.2), 132 ($499.99, 4.4)


def agent_for(
    responses: list[LlmResponse], catalog: FakeCatalog, settings: Settings
) -> tuple[ToolLoopShoppingAgent, ScriptedLlmClient]:
    llm = ScriptedLlmClient(responses)
    return ToolLoopShoppingAgent(llm, catalog, settings), llm


def results_at(llm: ScriptedLlmClient, call_index: int) -> list[dict[str, Any]]:
    """Every tool result the model saw at call `call_index`, in call order."""
    last = llm.calls[call_index].messages[-1]
    assert last.role == "tool"
    return [r.model_dump() for r in last.tool_results]


def ids(group: ProductGroup) -> list[int]:
    return [p.id for p in group.products]


def r(request_id: str, label: str, **limits: float) -> dict[str, Any]:
    return {"id": request_id, "label": label, **limits}


def both(*calls: Any) -> LlmResponse:
    return LlmResponse(tool_calls=list(calls))


# ---------- the declaration ----------
async def test_declaration_and_searches_in_one_response_run_the_declaration_first(
    catalog: FakeCatalog, settings: Settings
) -> None:
    # The declaration comes LAST in the response; the server still processes it first.
    agent, llm = agent_for(
        [
            both(
                call("search_products", request_id="r1", category=PHONES),
                declare_call(r("r1", "Phones", max_price=300)),
            ),
            show("Here you go.", ("Phones under $300", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a phone")

    search_result, declare_result = results_at(llm, 1)
    assert not search_result["is_error"]
    assert declare_result["content"]["declared"] == [
        {"id": "r1", "label": "Phones", "max_price": 300.0, "min_rating": None}
    ]
    assert ids(reply.groups[0]) == [128]


async def test_a_search_before_any_declaration_is_rejected_and_not_run(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            search(request_id="r1", category=PHONES),
            declare(r("r1", "Phones")),
            search(request_id="r1", category=PHONES),
            show("Phones.", ("Phones", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones")

    [rejected] = results_at(llm, 1)
    assert rejected["is_error"] and rejected["content"] == {"error": NOT_DECLARED}
    assert len(catalog.search_calls) == 1  # only the search after the declaration ran
    assert ids(reply.groups[0]) == [123, 128, 132]


async def test_a_search_for_an_undeclared_request_id_is_rejected(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Phones")),
                call("search_products", request_id="r9", category=PHONES),
            ),
            text("Sorry."),
        ],
        catalog,
        settings,
    )

    await agent.respond(history=[], user_text="phones")

    _, rejected = results_at(llm, 1)
    assert rejected["is_error"]
    assert "Unknown request_id 'r9'" in rejected["content"]["error"]
    assert "r1" in rejected["content"]["error"]
    assert catalog.search_calls == []


async def test_a_search_without_a_request_id_is_rejected(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [both(declare_call(), call("search_products", category=PHONES)), text("Sorry.")],
        catalog,
        settings,
    )

    await agent.respond(history=[], user_text="phones")

    _, rejected = results_at(llm, 1)
    assert rejected["is_error"] and "request_id" in rejected["content"]["error"]
    assert catalog.search_calls == []


@pytest.mark.parametrize(
    "requests",
    [
        [],  # at least one request
        [{"id": "r1"}],  # a label is required
        [r("r1", "A"), r("r1", "B")],  # ids are unique
        [r("r1", "A", max_price=-1)],
        [r("r1", "A", min_rating=6)],
        [r(f"r{i}", "A") for i in range(5)],  # at most 4
        [{"id": "r1", "label": "A", "brand": "x"}],  # no unknown fields
    ],
)
async def test_an_invalid_declaration_is_an_error_and_freezes_nothing(
    requests: list[dict[str, Any]], catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            LlmResponse(tool_calls=[call("declare_requests", requests=requests)]),
            declare(r("r1", "Phones", max_price=300)),  # the corrected call is accepted
            search(request_id="r1", category=PHONES),
            show("Phones.", ("Phones", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones")

    [rejected] = results_at(llm, 1)
    assert rejected["is_error"]
    [accepted] = results_at(llm, 2)
    assert not accepted["is_error"]
    assert catalog.search_calls[0].max_price == 300
    assert ids(reply.groups[0]) == [128]


async def test_the_request_set_is_frozen_for_the_rest_of_the_turn(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            declare(r("r1", "Phones", max_price=300)),
            # A later declaration tries to drop the limit and add a request: rejected.
            declare(r("r1", "Phones"), r("r2", "Laptops")),
            both(
                call("search_products", request_id="r1", category=PHONES),
                call("search_products", request_id="r2", category="laptops"),
            ),
            show("Phones.", ("Phones", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones")

    [second] = results_at(llm, 2)
    assert second["is_error"]
    assert "already declared" in second["content"]["error"]
    phones, laptops = results_at(llm, 3)
    assert phones["content"]["limits_applied"]["max_price"] == 300  # the first declaration
    assert laptops["is_error"] and "Unknown request_id 'r2'" in laptops["content"]["error"]
    assert ids(reply.groups[0]) == [128]


async def test_two_declarations_in_one_response_keep_the_first(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Phones", max_price=200)),
                declare_call(r("r1", "Phones")),
                call("search_products", request_id="r1", category=PHONES),
            ),
            show("Phones.", ("Phones", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones")

    first, second, _ = results_at(llm, 1)
    assert not first["is_error"] and second["is_error"]
    assert ids(reply.groups[0]) == [128]


# ---------- hard limits, enforced by code within the turn ----------
@pytest.mark.parametrize(
    ("given", "effective"),
    [
        ({}, 300.0),  # the declared limit applies without being repeated
        ({"max_price": 2000}, 300.0),  # a looser search limit can't loosen it
        ({"max_price": 200}, 200.0),  # a stricter one tightens it
    ],
)
async def test_the_declared_max_price_is_enforced_on_every_normal_search(
    given: dict[str, Any], effective: float, catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Phones", max_price=300)),
                call("search_products", request_id="r1", category=PHONES, **given),
            ),
            show("Phones.", ("Phones", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones")

    [query] = catalog.search_calls
    assert query.max_price == effective
    _, result = results_at(llm, 1)
    assert result["content"]["limits_applied"] == {"max_price": effective, "min_rating": None}
    [group] = reply.groups
    assert all(p.price <= 300 for p in group.products)
    assert group.filters.max_price == effective  # the filters are the search that ran
    assert group.request_limits == RequestLimits(max_price=300)


async def test_a_later_search_in_the_same_turn_cannot_loosen_the_limits(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Phones", max_price=300, min_rating=4.1)),
                call("search_products", request_id="r1", category=PHONES),
            ),
            # Second step: the model tries to widen both limits.
            search(request_id="r1", category=PHONES, max_price=5000, min_rating=0),
            show("Phones.", ("Phones", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones")

    # With the limits enforced, the second search equals the first: it is not run again.
    assert [(q.max_price, q.min_rating) for q in catalog.search_calls] == [(300, 4.1)]
    [second] = results_at(llm, 2)
    assert second["content"]["search_id"] == "s1"
    assert second["content"]["limits_applied"] == {"max_price": 300, "min_rating": 4.1}
    assert "note" in second["content"]
    assert ids(reply.groups[0]) == [128]  # $149.99, rated 4.2


@pytest.mark.parametrize(
    ("given", "effective"),
    [({}, 4.3), ({"min_rating": 1}, 4.3), ({"min_rating": 4.5}, 4.5)],
)
async def test_the_declared_min_rating_is_enforced_as_the_stricter_value(
    given: dict[str, Any], effective: float, catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Phones", min_rating=4.3)),
                call("search_products", request_id="r1", category=PHONES, **given),
            ),
            show("Phones.", ("Phones", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones")

    assert catalog.search_calls[0].min_rating == effective
    assert all(p.rating is not None and p.rating >= 4.3 for p in reply.groups[0].products)


async def test_each_request_gets_its_own_limits(catalog: FakeCatalog, settings: Settings) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Phones", max_price=300), r("r2", "Shoes", max_price=100)),
                call("search_products", request_id="r1", category=PHONES),
                call("search_products", request_id="r2", category="mens-shoes"),
            ),
            show("Here.", ("Phones", "s1"), ("Shoes", "s2")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a phone and shoes")

    assert [q.max_price for q in catalog.search_calls] == [300, 100]
    assert [ids(g) for g in reply.groups] == [[128], [90]]
    assert [g.request_limits for g in reply.groups] == [
        RequestLimits(max_price=300),
        RequestLimits(max_price=100),
    ]


async def test_the_same_search_for_two_requests_runs_for_each(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "A"), r("r2", "B")),
                call("search_products", request_id="r1", category=PHONES),
                call("search_products", request_id="r2", category=PHONES),
            ),
            show("Here.", ("A", "s1"), ("B", "s2")),
        ],
        catalog,
        settings,
    )

    await agent.respond(history=[], user_text="x")

    _, first, second = results_at(llm, 1)
    assert (first["content"]["search_id"], second["content"]["search_id"]) == ("s1", "s2")
    assert "note" not in second["content"]


# ---------- no limit ever comes from the user's text ----------
async def test_limit_words_in_the_user_text_never_become_a_limit(
    catalog: FakeCatalog, settings: Settings
) -> None:
    """Limits come only from `declare_requests`: here the model declared none, so "under $100"
    in the text limits nothing (a misread is the model's, and only for this turn)."""
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Phones")),
                call("search_products", request_id="r1", category=PHONES),
            ),
            show("Phones.", ("Phones", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones under $100 rated 4.5 or more")

    [query] = catalog.search_calls
    assert (query.max_price, query.min_rating) == (None, None)
    [group] = reply.groups
    assert ids(group) == [123, 128, 132]  # all over $100
    assert group.request_limits == RequestLimits()


# ---------- the turn is the scope ----------
async def test_declarations_do_not_leak_into_the_next_turn(
    catalog: FakeCatalog, settings: Settings
) -> None:
    llm = ScriptedLlmClient(
        [
            # Turn 1: phones, max $300.
            both(
                declare_call(r("r1", "Phones", max_price=300)),
                call("search_products", request_id="r1", category=PHONES),
            ),
            show("Phones.", ("Phones under $300", "s1")),
            # Turn 2: the same request id, now declared without a limit.
            both(
                declare_call(r("r1", "Phones")),
                call("search_products", request_id="r1", category=PHONES),
            ),
            show("All phones.", ("Phones", "s1")),
        ]
    )
    agent = ToolLoopShoppingAgent(llm, catalog, settings)

    first = await agent.respond(history=[], user_text="phones under $300")
    second = await agent.respond(history=[], user_text="phones, any price")

    assert [q.max_price for q in catalog.search_calls] == [300, None]
    assert ids(first.groups[0]) == [128]
    assert ids(second.groups[0]) == [123, 128, 132]
    assert second.groups[0].request_limits == RequestLimits()


async def test_a_new_turn_starts_with_no_declaration(
    catalog: FakeCatalog, settings: Settings
) -> None:
    llm = ScriptedLlmClient(
        [
            both(
                declare_call(r("r1", "Phones", max_price=300)),
                call("search_products", request_id="r1", category=PHONES),
            ),
            show("Phones.", ("Phones", "s1")),
            # Turn 2 searches "r1" without declaring it again: rejected.
            search(request_id="r1", category=PHONES),
            text("Sorry."),
        ]
    )
    agent = ToolLoopShoppingAgent(llm, catalog, settings)

    await agent.respond(history=[], user_text="phones under $300")
    await agent.respond(history=[], user_text="cheaper?")

    [rejected] = results_at(llm, 3)
    assert rejected["content"] == {"error": NOT_DECLARED}
    assert len(catalog.search_calls) == 1


# ---------- related searches and groups ----------
async def test_a_related_search_ignores_the_limits_and_gives_a_related_group(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000)),
                call("search_products", request_id="r1", category="laptops"),
                call("search_products", request_id="r1", category="laptops", related=True),
            ),
            show(
                "No laptop is under $1,000; these are the closest.",
                ("Laptops under $1,000", "s1"),
                ("Laptops above $1,000", "s2"),
            ),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a laptop")

    assert [q.max_price for q in catalog.search_calls] == [1000, None]
    _, constrained, related = results_at(llm, 1)
    assert constrained["content"]["related"] is False
    assert related["content"]["related"] is True
    assert related["content"]["limits_applied"] == {"max_price": None, "min_rating": None}
    assert related["content"]["note_related"] == RELATED_NOTE
    match, other = reply.groups
    assert (match.kind, match.products) == ("match", [])
    assert other.kind == "related"
    assert ids(other) == [78, 80, 81]
    assert other.request_limits == RequestLimits(max_price=1000)  # the request's, for history


async def test_a_related_search_may_take_its_own_limits(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000)),
                call(
                    "search_products",
                    request_id="r1",
                    category="laptops",
                    related=True,
                    max_price=1200,
                ),
            ),
            show("Closest.", ("Close to budget", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a laptop")

    assert catalog.search_calls[0].max_price == 1200
    assert [g.kind for g in reply.groups] == ["match", "related"]
    assert ids(reply.groups[1]) == [81]


async def test_a_related_search_group_stays_related_even_if_marked_match(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000)),
                call("search_products", request_id="r1", category="laptops", related=True),
            ),
            LlmResponse(
                tool_calls=[
                    call(
                        "show_results",
                        message="Here.",
                        groups=[{"label": "Laptops", "search_id": "s1", "kind": "match"}],
                    )
                ]
            ),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a laptop")

    # Over-budget laptops never become matches; the request gets its "No matches" group.
    assert [(g.label, g.kind, ids(g)) for g in reply.groups] == [
        ("Laptops", "match", []),
        ("Laptops", "related", [78, 80, 81]),
    ]


async def test_the_model_may_mark_a_group_of_a_normal_search_related(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Silver phones")),
                call("search_products", request_id="r1", category=PHONES, keywords=["silver"]),
            ),
            LlmResponse(
                tool_calls=[
                    call(
                        "show_results",
                        message="No phone states silver; these are the closest.",
                        groups=[
                            {
                                "label": "Phones",
                                "search_id": "s1",
                                "product_ids": [128, 132],
                                "kind": "related",
                            }
                        ],
                    )
                ]
            ),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="x")

    assert [(g.label, g.kind, ids(g)) for g in reply.groups] == [
        ("Silver phones", "match", []),
        ("Phones", "related", [128, 132]),
    ]


async def test_a_related_search_is_not_a_repeat_of_the_same_normal_search(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = agent_for(
        [
            both(
                declare_call(r("r1", "Phones")),
                call("search_products", request_id="r1", category=PHONES),
                call("search_products", request_id="r1", category=PHONES, related=True),
            ),
            text("Done."),
        ],
        catalog,
        settings,
    )

    await agent.respond(history=[], user_text="x")

    _, normal, related = results_at(llm, 1)
    assert (normal["content"]["search_id"], related["content"]["search_id"]) == ("s1", "s2")
    assert len(catalog.search_calls) == 2


# ---------- the automatic "No matches" group ----------
async def test_a_declared_request_without_a_match_group_gets_an_empty_one(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Phones", max_price=300), r("r2", "Laptops", max_price=1000)),
                call("search_products", request_id="r1", category=PHONES),
                call("search_products", request_id="r2", category="laptops"),
            ),
            # The model forgets r2's (empty) group.
            show("Phones under $300.", ("Phones under $300", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a phone and a laptop")

    assert reply.groups == [
        ProductGroup(
            label="Phones under $300",
            products=reply.groups[0].products,
            filters=SearchFilters(category=PHONES, max_price=300),
            request_limits=RequestLimits(max_price=300),
        ),
        ProductGroup(
            label="Laptops",
            products=[],
            kind="match",
            request_limits=RequestLimits(max_price=1000),
        ),
    ]
    assert ids(reply.groups[0]) == [128]


async def test_groups_come_as_matches_then_no_matches_then_related(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000), r("r2", "Phones", max_price=300)),
                call("search_products", request_id="r1", category="laptops", related=True),
                call("search_products", request_id="r2", category=PHONES),
            ),
            # The model lists the related group first.
            show("Here.", ("Laptops above $1,000", "s1"), ("Phones", "s2")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a laptop and a phone")

    assert [(g.label, g.kind, bool(g.products)) for g in reply.groups] == [
        ("Phones", "match", True),
        ("Laptops", "match", False),  # added: r1 has no match group
        ("Laptops above $1,000", "related", True),
    ]


async def test_an_empty_related_group_is_dropped(catalog: FakeCatalog, settings: Settings) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Laptops", max_price=1000)),
                call("search_products", request_id="r1", category="laptops"),
                call("search_products", request_id="r1", keywords=["zzzz"], related=True),
            ),
            show("Nothing.", ("Laptops", "s1"), ("Other", "s2")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a laptop")

    assert [(g.label, g.kind, g.products) for g in reply.groups] == [("Laptops", "match", [])]


async def test_no_matches_group_is_not_added_when_show_results_is_rejected_twice(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Phones")),
                call("search_products", request_id="r1", category=PHONES),
            ),
            show("Here.", ("Phones", "s9")),
            show("Here.", ("Phones", "s9")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones")

    assert reply.groups == []  # matches may exist: "No matches" would be wrong


async def test_no_matches_group_is_not_added_to_a_text_only_reply(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for(
        [
            both(
                declare_call(r("r1", "Phones")),
                call("search_products", request_id="r1", category=PHONES),
            ),
            text("Which brand do you prefer?"),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones")

    assert reply == AgentReply(content="Which brand do you prefer?", tool_calls=reply.tool_calls)


async def test_out_of_catalog_needs_no_declaration(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = agent_for([text("The catalog has no services.")], catalog, settings)

    reply = await agent.respond(history=[], user_text="book me a haircut")

    assert (reply.groups, reply.tool_calls, catalog.search_calls) == ([], [], [])


# ---------- history: the declared limits reach the next turn as text ----------
async def test_the_next_turn_sees_the_declared_limits_in_the_history(
    catalog: FakeCatalog, settings: Settings
) -> None:
    llm = ScriptedLlmClient(
        [
            both(
                declare_call(r("r1", "Phones", max_price=300)),
                call("search_products", request_id="r1", category=PHONES),
                call("search_products", request_id="r1", category=PHONES, related=True),
            ),
            show("Here.", ("Phones under $300", "s1"), ("Pricier phones", "s2", [132])),
            text("ok"),
        ]
    )
    agent = ToolLoopShoppingAgent(llm, catalog, settings)
    first = await agent.respond(history=[], user_text="phones under $300")
    history = [
        MessageOut.model_validate(
            {
                "id": "u1",
                "chat_id": "c",
                "role": "user",
                "content": "phones under $300",
                "status": "completed",
                "created_at": "2026-12-01T00:00:00Z",
            }
        ),
        MessageOut.model_validate(
            {
                "id": "a1",
                "chat_id": "c",
                "role": "assistant",
                "content": first.content,
                "status": "completed",
                "groups": [g.model_dump() for g in first.groups],
                "created_at": "2026-12-01T00:00:01Z",
            }
        ),
    ]

    await agent.respond(history=history, user_text="only Realme")

    assistant_turn = llm.calls[2].messages[1]
    assert assistant_turn.text == (
        "Here.\n"
        "[shown: Phones under $300 (max $300) → 128 ($149.99)]\n"
        "[related: Pricier phones (max $300) → 132 ($499.99)]"
    )


async def test_the_whole_fixture_category_is_what_the_limit_tests_assume(
    catalog: FakeCatalog,
) -> None:
    result = await catalog.search(SearchQuery(category=PHONES))
    assert [(p.id, p.price, p.rating) for p in result.products] == [
        (123, 1099.99, 4.12),
        (128, 149.99, 4.2),
        (132, 499.99, 4.4),
    ]
