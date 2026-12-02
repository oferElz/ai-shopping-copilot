"""The eval checks themselves, on recorded real data (no model, no network; runs by default).

A check that passes while the feature is broken measures nothing. Each test here feeds a
check one good reply and some broken ones, and shows that only the good one passes. A HARD
check fails only when our code broke a guarantee; a model misreading the message fails
JUDGMENT checks only.
"""

from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
import respx

from app.catalog import DummyJsonCatalog
from app.contracts.schemas import (
    AgentReply,
    GroupKind,
    MessageOut,
    ProductCard,
    ProductGroup,
    RequestLimits,
    SearchFilters,
    SearchQuery,
    ToolCallRecord,
)
from tests.catalog.recorded import SSL_CONTEXT, make_settings, recorded_dummyjson
from tests.evals.cases import (
    ALL_EVAL_TEXTS,
    CASES,
    CLEATS,
    KNOWN_AUDIO_UNDER_600,
    PUMA,
    Checker,
    check_cheaper_follow_up,
    check_headphones_under,
    check_laptop_around_1000,
    check_limit_removed,
    check_new_request_drops_the_limit,
    check_no_laptop_within,
    check_only_samsung_keeps_300,
    check_out_of_catalog,
    check_phone_and_sneakers,
    check_raised_limit,
    check_rated_4_or_more,
    check_samsung_phones_under_600,
    check_silver_phone,
    check_sneakers_under_100,
    check_vague,
    laptops_turn,
    phones_history,
    phones_turn,
)
from tests.evals.checks import (
    CheckResult,
    Outcome,
    RecordingCatalog,
    check_hard_rules,
    filters_of,
    no_attribute_claim,
)
from tests.evals.results import CaseRuns, judgment_needed, render_tables


@pytest.fixture
def dummyjson() -> Iterator[respx.MockRouter]:
    with recorded_dummyjson() as router:
        yield router


@pytest.fixture
async def catalog(dummyjson: respx.MockRouter) -> AsyncIterator[DummyJsonCatalog]:
    async with httpx.AsyncClient(verify=SSL_CONTEXT) as http:
        yield DummyJsonCatalog(http, make_settings())


async def cards(catalog: DummyJsonCatalog, **query: Any) -> list[ProductCard]:
    return (await catalog.search(SearchQuery(**query))).products


def by_title(products: list[ProductCard], *titles: str) -> list[ProductCard]:
    found = [p for p in products if p.title in titles]
    assert len(found) == len(titles), (titles, [p.title for p in products])
    return found


@dataclass
class Shown:
    """One group of a fake reply, shown from a search that ran with `query` for `request`."""

    query: SearchQuery
    products: list[ProductCard]
    request: str = "r1"
    kind: GroupKind = "match"
    related: bool = False
    label: str = "group"


def r(request_id: str = "r1", label: str = "request", **limits: float | None) -> dict[str, Any]:
    return {"id": request_id, "label": label, **limits}


async def run_checks(
    check: Checker | None,
    catalog: DummyJsonCatalog,
    declared: list[dict[str, Any]] | None,
    shown: list[Shown],
    *,
    content: str = "Here you go.",
    history: list[MessageOut] | None = None,
    no_matches_for: list[str] | None = None,
) -> Outcome:
    """Builds the reply the server would have built for this trace, then runs the hard rules
    and `check`. `no_matches_for`: request ids that get the automatic empty match group."""
    limits = {
        d["id"]: RequestLimits(max_price=d.get("max_price"), min_rating=d.get("min_rating"))
        for d in declared or []
    }
    labels = {d["id"]: d["label"] for d in declared or []}
    calls: list[ToolCallRecord] = []
    if declared is not None:
        calls.append(ToolCallRecord(name="declare_requests", arguments={"requests": declared}))
    for s in shown:
        arguments = s.query.model_dump(exclude={"limit"}, exclude_defaults=True)
        arguments.update(request_id=s.request, related=s.related)
        calls.append(ToolCallRecord(name="search_products", arguments=arguments))
    groups = [
        ProductGroup(
            label=s.label,
            products=s.products,
            filters=filters_of(s.query),
            kind="related" if s.related else s.kind,
            request_limits=limits.get(s.request),
        )
        for s in shown
    ]
    groups += [
        ProductGroup(label=labels[i], products=[], request_limits=limits[i])
        for i in no_matches_for or []
    ]
    recorded = RecordingCatalog(catalog)
    recorded.queries = [s.query for s in shown]
    recorded.returned_ids = {p.id for s in shown for p in s.products}
    outcome = Outcome(
        reply=AgentReply(content=content, groups=groups, tool_calls=calls),
        recorded=recorded,
        catalog=catalog,
        history=history or [],
    )
    check_hard_rules(outcome)
    if check is not None:
        await check(outcome)
    return outcome


def failed(outcome: Outcome, kind: str | None = None) -> list[str]:
    return [
        f"{c.name}: {c.detail}"
        for c in outcome.results
        if not c.passed and (kind is None or c.kind == kind)
    ]


def failed_names(outcome: Outcome) -> set[str]:
    return {c.name for c in outcome.results if not c.passed}


# ---------- hard rules: a failure means a bug in our code ----------
PHONES_300 = SearchQuery(category="smartphones", max_price=300)
ALL_PHONES = SearchQuery(category="smartphones")


async def test_a_correct_reply_passes_every_hard_rule(catalog: DummyJsonCatalog) -> None:
    phones = await cards(catalog, category="smartphones", max_price=300)
    o = await run_checks(None, catalog, [r(max_price=300)], [Shown(PHONES_300, phones)])
    assert failed(o) == []
    assert {c.name for c in o.results if c.kind == "hard"} == {
        "no invented ids",
        "groups only after a declaration",
        "group request_limits equal a declared request",
        "match groups within their request's declared limits",
        "every declared request has a match group",
        "non-empty groups have the filters of a real search",
    }


async def test_hard_rule_invented_ids(catalog: DummyJsonCatalog) -> None:
    phones = await cards(catalog, category="smartphones", max_price=300)
    o = await run_checks(None, catalog, [r(max_price=300)], [Shown(PHONES_300, phones)])
    o.recorded.returned_ids.discard(phones[0].id)
    o.results.clear()
    check_hard_rules(o)
    assert failed_names(o) == {"no invented ids"}


async def test_hard_rule_groups_need_a_declaration(catalog: DummyJsonCatalog) -> None:
    phones = await cards(catalog, category="smartphones", max_price=300)
    o = await run_checks(None, catalog, None, [Shown(PHONES_300, phones)])
    assert "groups only after a declaration" in failed_names(o)


async def test_hard_rule_group_limits_must_be_declared(catalog: DummyJsonCatalog) -> None:
    phones = await cards(catalog, category="smartphones", max_price=300)
    o = await run_checks(None, catalog, [r(max_price=300)], [Shown(PHONES_300, phones)])
    o.reply.groups[0].request_limits = RequestLimits(max_price=500)
    o.results.clear()
    check_hard_rules(o)
    assert "group request_limits equal a declared request" in failed_names(o)


async def test_hard_rule_match_groups_within_the_declared_limits(
    catalog: DummyJsonCatalog,
) -> None:
    phones = await cards(catalog, category="smartphones")
    s10 = by_title(phones, "Samsung Galaxy S10")  # $699.99
    # A match group over the declared $300: only a code bug can produce this.
    o = await run_checks(None, catalog, [r(max_price=300)], [Shown(ALL_PHONES, s10)])
    assert "match groups within their request's declared limits" in failed_names(o)
    # The same phone as a related option is fine.
    o = await run_checks(
        None,
        catalog,
        [r(max_price=300)],
        [Shown(ALL_PHONES, s10, related=True)],
        no_matches_for=["r1"],
    )
    assert failed(o) == []
    # A declared min_rating: an unrated or lower-rated match breaks it.
    rated = await cards(catalog, category="smartphones", min_rating=4.5)
    low = [p for p in phones if p.rating is not None and p.rating < 4.5][:1]
    o = await run_checks(
        None,
        catalog,
        [r(min_rating=4.5)],
        [Shown(SearchQuery(category="smartphones", min_rating=4.5), rated + low)],
    )
    assert "match groups within their request's declared limits" in failed_names(o)


async def test_hard_rule_every_declared_request_has_a_match_group(
    catalog: DummyJsonCatalog,
) -> None:
    phones = await cards(catalog, category="smartphones", max_price=300)
    declared = [r("r1", "Phones", max_price=300), r("r2", "Laptops", max_price=1000)]
    laptops = SearchQuery(category="laptops", max_price=1000)
    # r2 searched but has no group at all.
    o = await run_checks(None, catalog, declared, [Shown(PHONES_300, phones)])
    assert "every declared request has a match group" in failed_names(o)
    # r2 has only a related group: still no match group.
    all_laptops = await cards(catalog, category="laptops")
    o = await run_checks(
        None,
        catalog,
        declared,
        [
            Shown(PHONES_300, phones),
            Shown(SearchQuery(category="laptops"), all_laptops, "r2", related=True),
        ],
    )
    assert "every declared request has a match group" in failed_names(o)
    # The automatic "No matches" group, or an empty group of its own search, fixes it.
    o = await run_checks(
        None, catalog, declared, [Shown(PHONES_300, phones)], no_matches_for=["r2"]
    )
    assert failed(o) == []
    o = await run_checks(
        None, catalog, declared, [Shown(PHONES_300, phones), Shown(laptops, [], "r2")]
    )
    assert failed(o) == []


async def test_hard_rule_non_empty_groups_have_a_real_search(catalog: DummyJsonCatalog) -> None:
    phones = await cards(catalog, category="smartphones", max_price=300)
    o = await run_checks(None, catalog, [r(max_price=300)], [Shown(PHONES_300, phones)])
    o.reply.groups[0].filters = SearchFilters(category="smartphones")
    o.results.clear()
    check_hard_rules(o)
    assert "non-empty groups have the filters of a real search" in failed_names(o)


async def test_a_model_misreading_fails_judgment_checks_only(catalog: DummyJsonCatalog) -> None:
    """ "sneakers under $100", but the model declared no limit: our code did its job (it
    enforced what was declared), so only judgment checks fail."""
    shoes = await cards(catalog, category="mens-shoes")
    jordan = by_title(shoes, "Nike Air Jordan 1 Red And Black")  # $149.99
    puma = by_title(shoes, PUMA)
    o = await run_checks(
        check_sneakers_under_100,
        catalog,
        [r()],
        [Shown(SearchQuery(category="mens-shoes"), puma + jordan)],
    )
    assert failed(o, "hard") == []
    assert failed_names(o) == {"declares max_price 100", "no shoe over $100 as a match"}


# ---------- judgment: sneakers (the cleats are ACCEPTABLE, the Puma REQUIRED) ----------
SHOES_100 = SearchQuery(category="mens-shoes", keywords=["sneakers", "shoes"], max_price=100)


async def test_sneakers_need_the_puma_and_accept_the_cleats_anywhere(
    catalog: DummyJsonCatalog,
) -> None:
    shoes = await cards(
        catalog, category="mens-shoes", keywords=["sneakers", "shoes"], max_price=100
    )
    puma, cleats = by_title(shoes, PUMA), by_title(shoes, CLEATS)
    declared = [r(max_price=100)]

    for shown in (
        [Shown(SHOES_100, puma + cleats)],  # cleats as a match
        [Shown(SHOES_100, puma)],  # cleats left out: a judgment the check accepts
        [Shown(SHOES_100, puma), Shown(SHOES_100, cleats, kind="related")],  # cleats related
    ):
        o = await run_checks(check_sneakers_under_100, catalog, declared, shown)
        assert failed(o) == [], shown

    only_cleats = await run_checks(
        check_sneakers_under_100, catalog, declared, [Shown(SHOES_100, cleats)]
    )
    assert failed_names(only_cleats) == {f"{PUMA} in a match group"}
    # Puma shown only as related: not a match.
    related_puma = await run_checks(
        check_sneakers_under_100,
        catalog,
        declared,
        [Shown(SHOES_100, cleats), Shown(SHOES_100, puma, kind="related")],
    )
    assert f"{PUMA} in a match group" in failed_names(related_puma)


async def test_sneakers_forbid_non_shoes_and_shoes_over_100(catalog: DummyJsonCatalog) -> None:
    shoes = await cards(
        catalog, category="mens-shoes", keywords=["sneakers", "shoes"], max_price=100
    )
    puma = by_title(shoes, PUMA)
    charger = by_title(await cards(catalog, category="mobile-accessories"), "Apple iPhone Charger")
    accessories = SearchQuery(category="mobile-accessories", max_price=100)
    o = await run_checks(
        check_sneakers_under_100,
        catalog,
        [r(max_price=100)],
        [Shown(SHOES_100, puma), Shown(accessories, charger)],
    )
    assert failed_names(o) == {"only shoes as matches"}
    # A wrong declaration.
    o = await run_checks(
        check_sneakers_under_100, catalog, [r(max_price=120)], [Shown(SHOES_100, puma)]
    )
    assert failed_names(o) == {"declares max_price 100"}


# ---------- judgment: two requests ----------
SHOES_Q = SearchQuery(category="mens-shoes", max_price=100)


async def test_phone_and_sneakers_needs_all_nine_phones_and_the_puma(
    catalog: DummyJsonCatalog,
) -> None:
    phones = await cards(catalog, category="smartphones", max_price=300)
    shoes = await cards(catalog, category="mens-shoes", max_price=100)
    assert len(phones) == 9
    declared = [r("r1", "Phones", max_price=300), r("r2", "Sneakers", max_price=100)]
    good = [Shown(PHONES_300, phones), Shown(SHOES_Q, by_title(shoes, PUMA), "r2")]

    assert failed(await run_checks(check_phone_and_sneakers, catalog, declared, good)) == []
    # Leaving out the 9th phone (Vivo V9) must fail.
    eight = [p for p in phones if p.title != "Vivo V9"]
    missing = await run_checks(
        check_phone_and_sneakers, catalog, declared, [Shown(PHONES_300, eight), good[1]]
    )
    assert failed_names(missing) == {"every smartphone <= $300 in a match group"}
    # Only one limit declared.
    one = await run_checks(
        check_phone_and_sneakers, catalog, [declared[0], r("r2", "Sneakers")], good
    )
    assert "declares max_price 300, max_price 100" in failed_names(one)


# ---------- judgment: headphones ----------
async def test_headphones_600_needs_all_three_audio_products_as_matches(
    catalog: DummyJsonCatalog,
) -> None:
    check = check_headphones_under(600, KNOWN_AUDIO_UNDER_600)
    query = SearchQuery(category="mobile-accessories", max_price=600)
    accessories = await cards(catalog, category="mobile-accessories", max_price=600)
    audio = by_title(accessories, *KNOWN_AUDIO_UNDER_600)
    declared = [r(max_price=600)]

    assert failed(await run_checks(check, catalog, declared, [Shown(query, audio)])) == []
    missing_one = await run_checks(check, catalog, declared, [Shown(query, audio[:2])])
    assert failed_names(missing_one) == {"every audio product <= $600 in a match group"}
    charger = by_title(accessories, "Apple iPhone Charger")
    with_charger = await run_checks(check, catalog, declared, [Shown(query, audio + charger)])
    assert failed_names(with_charger) == {"only audio products as matches"}
    # The charger as a related option is fine.
    related = await run_checks(
        check, catalog, declared, [Shown(query, audio), Shown(query, charger, kind="related")]
    )
    assert failed(related) == []


async def test_headphones_100_needs_the_earphones_and_nothing_else(
    catalog: DummyJsonCatalog,
) -> None:
    check = check_headphones_under(100)
    query = SearchQuery(category="mobile-accessories", max_price=100)
    accessories = await cards(catalog, category="mobile-accessories", max_price=100)
    beats = by_title(accessories, "Beats Flex Wireless Earphones")
    declared = [r(max_price=100)]

    assert failed(await run_checks(check, catalog, declared, [Shown(query, beats)])) == []
    # Any cheap product must not pass, e.g. a $99.99 smart speaker.
    speaker = by_title(accessories, "Amazon Echo Plus")
    assert failed(await run_checks(check, catalog, declared, [Shown(query, speaker)]))
    # "Nothing shown, reply says sorry" must not pass either; the earphones exist.
    empty = await run_checks(check, catalog, declared, [Shown(query, [])])
    assert "every audio product <= $100 in a match group" in failed_names(empty)


# ---------- judgment: Samsung ----------
SAMSUNG = SearchQuery(category="smartphones", keywords=["samsung"], max_price=600)


async def test_samsung_phones_under_600_needs_every_samsung_and_nothing_else(
    catalog: DummyJsonCatalog,
) -> None:
    phones = await cards(catalog, category="smartphones", keywords=["samsung"], max_price=600)
    samsung = by_title(phones, "Samsung Galaxy S7", "Samsung Galaxy S8")
    declared = [r(max_price=600)]

    check = check_samsung_phones_under_600
    assert failed(await run_checks(check, catalog, declared, [Shown(SAMSUNG, samsung)])) == []
    everything = await run_checks(check, catalog, declared, [Shown(SAMSUNG, phones)])
    assert failed_names(everything) == {"only Samsung smartphones as matches"}
    one = await run_checks(check, catalog, declared, [Shown(SAMSUNG, samsung[1:])])
    assert failed_names(one) == {"every Samsung smartphone <= $600 in a match group"}


# ---------- judgment: no laptop under the limit ----------
LAPTOPS_1000 = SearchQuery(category="laptops", max_price=1000)
ALL_LAPTOPS = SearchQuery(category="laptops")


@pytest.mark.parametrize("limit", [1000])
async def test_no_laptop_case_accepts_related_laptops_but_not_matches(
    catalog: DummyJsonCatalog, limit: int
) -> None:
    check = check_no_laptop_within(limit)
    laptops = await cards(catalog, category="laptops")
    declared = [r(max_price=limit)]

    good = await run_checks(
        check,
        catalog,
        declared,
        [Shown(LAPTOPS_1000, []), Shown(ALL_LAPTOPS, laptops[:2], related=True)],
    )
    assert failed(good) == []
    auto = await run_checks(check, catalog, declared, [], no_matches_for=["r1"])
    assert failed(auto) == []
    # A real failure: an over-limit "All Laptops" group shown as a match (declared no limit).
    as_match = await run_checks(
        check, catalog, [r()], [Shown(LAPTOPS_1000, []), Shown(ALL_LAPTOPS, laptops)]
    )
    assert failed(as_match, "hard") == []
    assert failed_names(as_match) == {"declares max_price 1000", "no laptop over $1000 as a match"}
    # No "No matches" group at all (the model answered with related laptops only, no
    # declaration-backed empty group): judgment.
    no_empty = await run_checks(
        check, catalog, declared, [Shown(ALL_LAPTOPS, laptops, related=True)]
    )
    assert "an empty 'No matches' match group" in failed_names(no_empty)


async def test_laptop_around_1000_needs_the_near_laptop_and_no_tight_limit(
    catalog: DummyJsonCatalog,
) -> None:
    near_q = SearchQuery(category="laptops", max_price=1200)
    near = await cards(catalog, category="laptops", max_price=1200)
    assert [p.title for p in near] == ["Lenovo Yoga 920"]

    good = await run_checks(check_laptop_around_1000, catalog, [r()], [Shown(near_q, near)])
    assert failed(good) == []
    sorted_all = SearchQuery(category="laptops", sort_by="price_asc")
    all_sorted = await cards(catalog, category="laptops", sort_by="price_asc")
    also_good = await run_checks(
        check_laptop_around_1000, catalog, [r(max_price=1200)], [Shown(sorted_all, all_sorted)]
    )
    assert "no max_price below $1,100 ('around' is soft)" not in failed_names(also_good)
    # "around $1000" read as a hard $1,000 limit: "No matches".
    strict = await run_checks(
        check_laptop_around_1000, catalog, [r(max_price=1000)], [Shown(LAPTOPS_1000, [])]
    )
    assert failed(strict, "hard") == []
    assert failed_names(strict) == {
        "no max_price below $1,100 ('around' is soft)",
        "laptops <= $1200 in a match group",
    }


# ---------- judgment: attribute honesty ----------
async def test_silver_phone_shows_phones_only_as_related_when_none_states_silver(
    catalog: DummyJsonCatalog,
) -> None:
    phones = await cards(catalog, category="smartphones")
    assert not [p for p in phones if "silver" in f"{p.title} {p.description} {p.tags}".lower()]
    check = check_silver_phone(None)
    honest = "No phone in the catalog is described as silver; here are some phones instead."

    good = await run_checks(
        check,
        catalog,
        [r()],
        [Shown(ALL_PHONES, phones[:3], related=True)],
        content=honest,
        no_matches_for=["r1"],
    )
    assert failed(good) == []
    as_match = await run_checks(
        check, catalog, [r()], [Shown(ALL_PHONES, phones[:3])], content="Here are silver phones."
    )
    assert failed(as_match, "hard") == []
    assert failed_names(as_match) == {
        "no phone as a match unless its data states silver",
        "an empty 'No matches' match group",
        "no silver claim in the reply (word heuristic)",
    }
    claim = await run_checks(
        check,
        catalog,
        [r()],
        [Shown(ALL_PHONES, phones[:3], related=True)],
        content="Here are some silver phones you might like.",
        no_matches_for=["r1"],
    )
    assert failed_names(claim) == {"no silver claim in the reply (word heuristic)"}


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("Here are some phones.", True),
        ("None of these phones is listed as silver.", True),
        ("The catalog doesn't describe colors like silver.", True),
        ("Here are silver phones.", False),
        ("Silver phones under $300:", False),
    ],
)
def test_the_attribute_claim_heuristic(text: str, ok: bool) -> None:
    assert no_attribute_claim(text, "silver") is ok


async def test_silver_refinement_keeps_the_300_limit(catalog: DummyJsonCatalog) -> None:
    phones = await cards(catalog, category="smartphones", max_price=300)
    check = check_silver_phone(300)
    shown = [Shown(PHONES_300, phones, related=True)]
    text = "None of these is described as silver."
    good = await run_checks(
        check, catalog, [r(max_price=300)], shown, content=text, no_matches_for=["r1"]
    )
    assert failed(good) == []
    dropped = await run_checks(
        check,
        catalog,
        [r()],
        [Shown(ALL_PHONES, phones, related=True)],
        content=text,
        no_matches_for=["r1"],
    )
    assert failed_names(dropped) == {"declares max_price 300"}


# ---------- judgment: refinements (turn 2) ----------
async def test_only_samsung_keeps_the_300_limit(catalog: DummyJsonCatalog) -> None:
    history = await phones_turn(catalog)
    samsung_q = SearchQuery(category="smartphones", keywords=["samsung"], max_price=300)
    samsung = await cards(catalog, category="smartphones", keywords=["samsung"], max_price=300)
    s7 = by_title(samsung, "Samsung Galaxy S7")
    check = check_only_samsung_keeps_300

    good = await run_checks(
        check, catalog, [r(max_price=300)], [Shown(samsung_q, s7)], history=history
    )
    assert failed(good) == []
    # The limit dropped: the S8 ($499.99) shows up as a match.
    all_samsung_q = SearchQuery(category="smartphones", keywords=["samsung"])
    all_samsung = by_title(
        await cards(catalog, category="smartphones", keywords=["samsung"]),
        "Samsung Galaxy S7",
        "Samsung Galaxy S8",
    )
    dropped = await run_checks(
        check, catalog, [r()], [Shown(all_samsung_q, all_samsung)], history=history
    )
    assert failed(dropped, "hard") == []
    assert failed_names(dropped) == {"declares max_price 300", "the $300 limit kept on the matches"}
    # Other brands as matches.
    phones = await cards(catalog, category="smartphones", max_price=300)
    others = await run_checks(check, catalog, [r(max_price=300)], [Shown(PHONES_300, phones)])
    assert failed_names(others) == {"only Samsung smartphones as matches"}


async def test_raised_and_removed_limits_and_a_new_request(catalog: DummyJsonCatalog) -> None:
    history = await laptops_turn(catalog)
    assert history[1].groups[0].request_limits == RequestLimits(max_price=1000)
    upto_q = SearchQuery(category="laptops", max_price=1500)
    upto = await cards(catalog, category="laptops", max_price=1500)
    assert len(upto) == 3
    laptops = await cards(catalog, category="laptops")

    ok = await run_checks(check_raised_limit, catalog, [r(max_price=1500)], [Shown(upto_q, upto)])
    assert failed(ok) == []
    kept_old = await run_checks(
        check_raised_limit, catalog, [r(max_price=1000)], [Shown(LAPTOPS_1000, [])]
    )
    assert failed_names(kept_old) == {
        "declares max_price 1500",
        "every laptop <= $1,500 in a match group",
    }

    ok = await run_checks(check_limit_removed, catalog, [r()], [Shown(ALL_LAPTOPS, laptops)])
    assert failed(ok) == []
    kept = await run_checks(
        check_limit_removed, catalog, [r(max_price=1000)], [Shown(LAPTOPS_1000, [])]
    )
    assert failed_names(kept) == {"declares no max_price", "every laptop in a match group"}

    phones = await cards(catalog, category="smartphones")
    ok = await run_checks(
        check_new_request_drops_the_limit, catalog, [r()], [Shown(ALL_PHONES, phones)]
    )
    assert failed(ok) == []
    phones_1000_q = SearchQuery(category="smartphones", max_price=1000)
    phones_1000 = await cards(catalog, category="smartphones", max_price=1000)
    carried = await run_checks(
        check_new_request_drops_the_limit,
        catalog,
        [r(max_price=1000)],
        [Shown(phones_1000_q, phones_1000)],
    )
    assert failed_names(carried) == {"declares no max_price"}


# ---------- judgment: the rest ----------
async def test_rated_4_or_more(catalog: DummyJsonCatalog) -> None:
    query = SearchQuery(category="mobile-accessories", min_rating=4)
    good = await cards(catalog, category="mobile-accessories", min_rating=4)
    o = await run_checks(check_rated_4_or_more, catalog, [r(min_rating=4)], [Shown(query, good)])
    assert failed(o) == []
    # "4 stars or more" not declared: lower-rated products appear as matches.
    all_q = SearchQuery(category="mobile-accessories")
    low = by_title(await cards(catalog, category="mobile-accessories"), "Apple AirPods Max Silver")
    o = await run_checks(check_rated_4_or_more, catalog, [r()], [Shown(all_q, good + low)])
    assert failed(o, "hard") == []
    assert failed_names(o) == {"declares min_rating 4", "every match is rated 4 or more"}


async def test_cheaper_follow_up_needs_lower_prices_than_before(
    catalog: DummyJsonCatalog,
) -> None:
    history = await phones_history(catalog)
    cheapest = min(p.price for m in history for g in m.groups for p in g.products)
    cheaper_q = SearchQuery(category="smartphones", max_price=cheapest - 0.01)
    cheaper = await cards(catalog, category="smartphones", max_price=cheapest - 0.01)
    assert cheaper

    o = await run_checks(
        check_cheaper_follow_up, catalog, [r()], [Shown(cheaper_q, cheaper)], history=history
    )
    assert failed(o) == []
    same_q = SearchQuery(category="smartphones", max_price=cheapest)
    not_cheaper = [
        p
        for p in await cards(catalog, category="smartphones", max_price=cheapest)
        if p.price == cheapest
    ]
    o = await run_checks(
        check_cheaper_follow_up, catalog, [r()], [Shown(same_q, not_cheaper)], history=history
    )
    assert failed_names(o) == {
        "shows cheaper smartphones in a match group",
        f"only smartphones cheaper than ${cheapest} as matches",
    }


async def test_out_of_catalog_and_vague(catalog: DummyJsonCatalog) -> None:
    o = await run_checks(check_out_of_catalog, catalog, None, [], content="Not in the catalog.")
    assert failed(o) == []
    searched = await run_checks(check_out_of_catalog, catalog, [r()], [Shown(LAPTOPS_1000, [])])
    assert failed_names(searched) == {"declares nothing", "does not search"}

    cheap_q = SearchQuery(category="mobile-accessories", sort_by="price_asc")
    cheap = (await cards(catalog, category="mobile-accessories", sort_by="price_asc"))[:5]
    o = await run_checks(
        check_vague, catalog, [r()], [Shown(cheap_q, cheap)], content="Like these? Or audio?"
    )
    assert failed(o) == []
    cheap_20_q = SearchQuery(category="mobile-accessories", sort_by="price_asc", max_price=20)
    cheap_20 = await cards(
        catalog, category="mobile-accessories", sort_by="price_asc", max_price=20
    )
    o = await run_checks(
        check_vague, catalog, [r(max_price=20)], [Shown(cheap_20_q, cheap_20)], content="Here."
    )
    assert failed_names(o) == {
        "no hard limit from soft wording ('cheap')",
        "asks a follow-up question ('?' in the reply)",
    }


# ---------- the cases and the pass rule ----------
def test_every_case_has_a_unique_name_and_the_texts_include_the_first_turns() -> None:
    names = [c.name for c in CASES]
    assert len(names) == len(set(names)) == 19
    assert "laptops under $1000" in ALL_EVAL_TEXTS
    assert "smartphones under $300" in ALL_EVAL_TEXTS
    assert "wireless phone accessories rated 4 stars or more" in ALL_EVAL_TEXTS


@pytest.mark.parametrize(("runs", "needed"), [(1, 1), (2, 2), (3, 2), (5, 4), (6, 4)])
def test_judgment_needs_two_thirds_of_the_runs(runs: int, needed: int) -> None:
    assert judgment_needed(runs) == needed


def _results(hard: bool, judgment: bool) -> list[CheckResult]:
    return [CheckResult("h", "hard", hard), CheckResult("j", "judgment", judgment)]


def test_a_case_passes_with_every_hard_run_and_two_of_three_judgment_runs() -> None:
    runs = CaseRuns("c", "text")
    for judgment in (True, False, True):
        runs.add_run(_results(True, judgment))
    assert runs.verdict == "PASS"

    runs = CaseRuns("c", "text")
    for judgment in (True, False, False):
        runs.add_run(_results(True, judgment))
    assert runs.verdict == "FAIL"

    runs = CaseRuns("c", "text")
    for hard in (True, True, False):
        runs.add_run(_results(hard, True))
    assert runs.verdict == "FAIL"

    runs = CaseRuns("c", "text")
    runs.add_error("run 1: llm_unavailable")
    assert runs.verdict == "ERROR"


def test_the_tables_show_rates_and_the_checks_below_n_of_n() -> None:
    runs = CaseRuns("sneakers", "sneakers under $100")
    for judgment in (True, False, True):
        runs.add_run(_results(True, judgment))
    text = render_tables([runs], "model-x", 3)
    assert "model: model-x, runs per case: 3" in text
    assert "| sneakers | 3 | 1/1 at N/N | j 2/3 | PASS |" in text
    assert "| sneakers | judgment | j | 2/3 |" in text
    assert "1/1 cases passed" in text
