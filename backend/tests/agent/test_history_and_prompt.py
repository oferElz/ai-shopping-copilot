"""History conversion, the G1 turn rules, and the system prompt."""

import json
import re
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

import pytest

from app.agent.history import (
    conversation_for_turn,
    history_to_llm_messages,
    normalize_turns,
    shown_line,
)
from app.agent.prompts import build_system_prompt
from app.agent.tools import default_tools
from app.contracts.schemas import (
    LlmMessage,
    MessageOut,
    ProductCard,
    ProductGroup,
    RequestLimits,
    ToolCall,
    ToolResult,
)
from app.testing import fakes
from tests.evals.cases import ALL_EVAL_TEXTS

RECORDED_FIXTURES = Path(__file__).resolve().parent.parent / "catalog" / "fixtures"
FAKE_FIXTURE = Path(fakes.__file__).resolve().parent / "fixtures" / "products.json"


def _card(product_id: int, price: float = 10) -> ProductCard:
    return ProductCard(
        id=product_id,
        title=f"P{product_id}",
        description="d",
        price=price,
        thumbnail="https://example.test/x.png",
        category="laptops",
    )


def _message(role: str, content: str, groups: list[ProductGroup] | None = None) -> MessageOut:
    return MessageOut(
        id=f"{role}-{content}",
        chat_id="c",
        role=role,  # type: ignore[arg-type]
        content=content,
        status="completed",
        groups=groups or [],
        created_at=datetime.now(UTC),
    )


def _pairs(messages: list[LlmMessage]) -> list[tuple[str, str | None]]:
    return [(m.role, m.text) for m in messages]


# ---------- shown lines ----------
def test_shown_line_lists_ids_with_their_card_prices() -> None:
    group = ProductGroup(
        label="Laptops under $2,000", products=[_card(7, 1099.99), _card(9, 1999.5)]
    )
    assert shown_line(group) == "[shown: Laptops under $2,000 → 7 ($1,099.99), 9 ($1,999.50)]"


def test_shown_line_for_an_empty_group_says_no_matches() -> None:
    group = ProductGroup(label="Laptops under $1,000", products=[])
    assert shown_line(group) == "[shown: Laptops under $1,000 → no matches]"


def test_history_conversion_keeps_order_and_adds_one_line_per_group() -> None:
    history = [
        _message("user", "phones and laptops"),
        _message(
            "assistant",
            "Here you go.",
            [
                ProductGroup(label="Phones", products=[_card(1), _card(2)]),
                ProductGroup(label="Laptops", products=[]),
            ],
        ),
        _message("user", "cheaper ones"),
        _message("assistant", "I can only help with the catalog."),
    ]

    messages = history_to_llm_messages(history)

    assert _pairs(messages) == [
        ("user", "phones and laptops"),
        (
            "assistant",
            "Here you go.\n[shown: Phones → 1 ($10.00), 2 ($10.00)]\n[shown: Laptops → no matches]",
        ),
        ("user", "cheaper ones"),
        ("assistant", "I can only help with the catalog."),
    ]
    assert all(m.tool_calls == [] and m.tool_results == [] for m in messages)


def test_history_skips_empty_messages_but_keeps_groups_without_text() -> None:
    history = [
        _message("user", "   "),
        _message("assistant", ""),
        _message("assistant", "", [ProductGroup(label="X", products=[_card(5)])]),
    ]

    messages = history_to_llm_messages(history)

    assert _pairs(messages) == [("assistant", "[shown: X → 5 ($10.00)]")]


# ---------- G1: turn rules ----------
def test_leading_assistant_turns_are_dropped() -> None:
    messages = [
        LlmMessage(role="assistant", text="a1"),
        LlmMessage(role="assistant", text="a2"),
        LlmMessage(role="user", text="u1"),
        LlmMessage(role="assistant", text="a3"),
    ]
    assert _pairs(normalize_turns(messages)) == [("user", "u1"), ("assistant", "a3")]


def test_back_to_back_user_turns_are_merged_in_order() -> None:
    messages = [
        LlmMessage(role="user", text="u1"),
        LlmMessage(role="user", text="u2"),
        LlmMessage(role="user", text="u3"),
        LlmMessage(role="assistant", text="a1"),
        LlmMessage(role="user", text="u4"),
    ]
    assert _pairs(normalize_turns(messages)) == [
        ("user", "u1\n\nu2\n\nu3"),
        ("assistant", "a1"),
        ("user", "u4"),
    ]


def test_back_to_back_assistant_text_turns_are_merged() -> None:
    messages = [
        LlmMessage(role="user", text="u1"),
        LlmMessage(role="assistant", text="a1"),
        LlmMessage(role="assistant", text="a2"),
    ]
    assert _pairs(normalize_turns(messages)) == [("user", "u1"), ("assistant", "a1\n\na2")]


def test_turns_with_tool_calls_or_results_are_never_merged() -> None:
    call = ToolCall(id="c1", name="search_products", arguments={"category": "laptops"})
    result = ToolResult(call_id="c1", name="search_products", content={})
    messages = [
        LlmMessage(role="user", text="u1"),
        LlmMessage(role="assistant", text="looking", tool_calls=[call]),
        LlmMessage(role="tool", tool_results=[result]),
        LlmMessage(role="assistant", tool_calls=[call]),
        LlmMessage(role="tool", tool_results=[result]),
    ]
    assert normalize_turns(messages) == messages


def test_no_user_turn_at_all_gives_nothing() -> None:
    assert normalize_turns([LlmMessage(role="assistant", text="a1")]) == []


@pytest.mark.parametrize(
    ("history", "expected"),
    [
        ([], [("user", "now")]),
        # The bounded history starts with an assistant reply.
        (
            [_message("assistant", "old"), _message("user", "u1"), _message("assistant", "a1")],
            [("user", "u1"), ("assistant", "a1"), ("user", "now")],
        ),
        # The reply to "u1" failed, so it is not in the history.
        (
            [_message("user", "u0"), _message("assistant", "a0"), _message("user", "u1")],
            [("user", "u0"), ("assistant", "a0"), ("user", "u1\n\nnow")],
        ),
        # Only an unanswered user message.
        ([_message("user", "u1")], [("user", "u1\n\nnow")]),
    ],
)
def test_conversation_for_turn_starts_with_user_and_alternates(
    history: list[MessageOut], expected: list[tuple[str, str]]
) -> None:
    messages = conversation_for_turn(history, "now")
    assert _pairs(messages) == expected
    roles = [m.role for m in messages]
    assert roles[0] == "user" and roles[-1] == "user"
    assert all(a != b for a, b in pairwise(roles))


# ---------- shown lines with declared limits ----------
@pytest.mark.parametrize(
    ("limits", "expected"),
    [
        (RequestLimits(max_price=300), "[shown: Phones (max $300) → 1 ($10.00)]"),
        (RequestLimits(max_price=1299.5), "[shown: Phones (max $1,299.50) → 1 ($10.00)]"),
        (RequestLimits(min_rating=4), "[shown: Phones (min rating 4) → 1 ($10.00)]"),
        (
            RequestLimits(max_price=1000, min_rating=4.5),
            "[shown: Phones (max $1,000, min rating 4.5) → 1 ($10.00)]",
        ),
        (RequestLimits(), "[shown: Phones (no limits) → 1 ($10.00)]"),
        (None, "[shown: Phones → 1 ($10.00)]"),  # an older snapshot without declared limits
    ],
)
def test_shown_line_carries_the_declared_limits(
    limits: RequestLimits | None, expected: str
) -> None:
    group = ProductGroup(label="Phones", products=[_card(1)], request_limits=limits)
    assert shown_line(group) == expected


def test_shown_line_marks_related_groups_and_empty_matches() -> None:
    related = ProductGroup(
        label="Laptops above budget",
        products=[_card(7, 1099.99)],
        kind="related",
        request_limits=RequestLimits(max_price=1000),
    )
    empty = ProductGroup(label="Laptops", products=[], request_limits=RequestLimits(max_price=1000))
    assert shown_line(related) == "[related: Laptops above budget (max $1,000) → 7 ($1,099.99)]"
    assert shown_line(empty) == "[shown: Laptops (max $1,000) → no matches]"


# ---------- prompt ----------
def test_prompt_lists_categories_and_key_rules() -> None:
    prompt = build_system_prompt(["laptops", "smartphones", "mens-shoes"])

    assert "laptops, smartphones, mens-shoes" in prompt
    for needle in ["search_products", "show_results", "USD", "Vague", "outside the catalog"]:
        assert needle in prompt
    assert "[shown:" in prompt


def test_prompt_has_the_round_2_rules() -> None:
    prompt = build_system_prompt(["mobile-accessories"])

    assert '["sofa", "couch", "settee"]' in prompt  # synonyms (a generic example)
    assert "Prefer a category" in prompt  # category browsing ...
    assert "`product_ids`" in prompt  # ... with the model's own selection
    assert "Never mention a price that is not on a shown card" in prompt
    assert 'shown as "No matches" automatically' in prompt
    assert '"truncated": true' in prompt
    assert "never mention how many results" in prompt
    assert "Never repeat a search" in prompt
    assert "search_id" in prompt


def test_prompt_has_the_session_10_rules() -> None:
    prompt = build_system_prompt(["mobile-accessories"])

    # The three kinds of requirements.
    assert "1. Hard limits" in prompt and "exact value" in prompt
    assert "not a hard limit: use `sort_by` instead" in prompt
    assert '"No limit" or "any price" means no limit' in prompt
    assert "do not convert it and do not declare a limit from it" in prompt
    assert "2. Product type" in prompt
    assert "3. Attributes and preferences" in prompt
    assert "only if its title, description, brand or tags state it" in prompt
    # Refinements are the model's decision; limits carry over only by declaring them again.
    assert "a new request or a refinement" in prompt
    assert "A new limit replaces the old one" in prompt
    assert "The app keeps no limits between messages" in prompt
    # The mechanics.
    assert "`declare_requests`" in prompt and "`request_id`" in prompt
    assert "`related: true`" in prompt and '`kind: "related"`' in prompt
    assert "Never say you found matches for a request that has only related options" in prompt
    assert "do not declare or search" in prompt  # out of catalog
    assert "[related: <label> (<declared limits>)" in prompt


def test_prompt_session_11_rules_point_to_the_search_hints() -> None:
    prompt = " ".join(build_system_prompt(["mobile-accessories"]).split())

    # "Try other synonyms" is only for keyword searches; a category search follows its hint.
    assert "No results from a keyword search: try once more" in prompt
    assert "No results from a category search: follow the hint in its result" in prompt
    # A related search for options over the limits must not repeat them.
    assert "For options over a request's limits, leave those limits out of the related" in prompt


def test_the_reverted_recall_first_rule_is_gone() -> None:
    prompt = build_system_prompt(["mobile-accessories"]).lower()
    assert "unsure" not in prompt
    assert "include it" not in prompt


def test_prompt_handles_no_categories() -> None:
    assert "none available" in build_system_prompt([])


# ---------- prompt hygiene ----------
def _all_text(value: object) -> list[str]:
    """Every string inside a tool spec (descriptions, enums, examples)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _all_text(v)]
    if isinstance(value, list):
        return [s for v in value for s in _all_text(v)]
    return []


def _model_facing_text() -> str:
    """The system prompt and every tool description, without the category list (which is the
    catalog's own data)."""
    specs = [tool.spec([]) for tool in default_tools()]
    parts = [build_system_prompt([])]
    for spec in specs:
        parts.append(spec.description)
        parts.extend(_all_text(spec.parameters))
    return "\n".join(parts).lower()


def _product_titles() -> list[str]:
    recorded = json.loads((RECORDED_FIXTURES / "products_all.json").read_text(encoding="utf-8"))
    fixture = json.loads(FAKE_FIXTURE.read_text(encoding="utf-8"))
    return sorted({p["title"] for p in recorded["products"]} | {p["title"] for p in fixture})


def test_the_prompt_and_tools_never_contain_an_eval_text() -> None:
    text = _model_facing_text()
    leaked = [t for t in ALL_EVAL_TEXTS if t.lower() in text]
    assert leaked == []


def test_the_prompt_and_tools_never_name_a_catalog_product() -> None:
    text = _model_facing_text()
    titles = _product_titles()
    assert len(titles) > 150  # the whole recorded catalog
    named = [t for t in titles if re.search(rf"\b{re.escape(t.lower())}\b", text)]
    assert named == []
