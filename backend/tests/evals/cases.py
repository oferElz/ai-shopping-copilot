"""The eval cases and their JUDGMENT checks. The HARD rules are the same for every
case (`checks.check_hard_rules`).

Each case lists, through its checks:
- REQUIRED products: must be in a match group;
- ACCEPTABLE products: may be in a match or a related group (not checked);
- FORBIDDEN products: must never be in a match group.
All three depend on how the model read the message, so they are judgment checks, and so is
every price or rating outcome that depends on the model's declaration. Expected products are
read from the live catalog at run time.

Multi-turn cases start from a stored first turn built exactly as the app stores it (the
user's message, then a reply whose groups carry the declared limits), so the eval measures the
second turn's reading alone and uses half the quota.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.contracts.protocols import ProductCatalog
from app.contracts.schemas import (
    MessageOut,
    ProductCard,
    ProductGroup,
    RequestLimits,
    SearchQuery,
)
from tests.evals.checks import (
    Outcome,
    catalog_products,
    declares_max_prices,
    expect_catalog,
    filters_of,
    forbidden_in_match,
    no_attribute_claim,
    required_in_match,
    states,
)

HistoryBuilder = Callable[[ProductCatalog], Awaitable[list[MessageOut]]]
Checker = Callable[[Outcome], Awaitable[None]]

AUDIO_TAG_WORDS = ("headphone", "earphone", "earbud")
AUDIO_CATEGORY = "mobile-accessories"  # where DummyJSON keeps its headphones and earphones
KNOWN_AUDIO_UNDER_600 = {
    "Apple AirPods Max Silver",
    "Apple Airpods",
    "Beats Flex Wireless Earphones",
}
SHOE_CATEGORY = "mens-shoes"
PUMA = "Puma Future Rider Trainers"
CLEATS = (
    "Nike Baseball Cleats"  # ACCEPTABLE for "sneakers": whether cleats are sneakers is judgment
)
KNOWN_SAMSUNG_UNDER_600 = {"Samsung Galaxy S7", "Samsung Galaxy S8"}
NEAR_1000 = 1200  # "around $1000": laptops up to this price count as near


@dataclass(frozen=True)
class EvalCase:
    name: str
    user_text: str
    check: Checker
    history: HistoryBuilder | None = None
    prior_text: str | None = None  # the first turn's user text, for multi-turn cases


# ---------- product kinds ----------
def is_audio(p: ProductCard) -> bool:
    return any(word in tag.lower() for tag in p.tags for word in AUDIO_TAG_WORDS)


def is_shoe(p: ProductCard) -> bool:
    return p.category.endswith("shoes")


def is_phone(p: ProductCard) -> bool:
    return p.category == "smartphones"


def is_laptop(p: ProductCard) -> bool:
    return p.category == "laptops"


def is_samsung(p: ProductCard) -> bool:
    return (p.brand or "").lower() == "samsung"


def named(products: list[ProductCard], *wanted: str) -> list[ProductCard]:
    found = [p for p in products if p.title in wanted]
    expect_catalog(
        {p.title for p in found} == set(wanted),
        f"the catalog changed: expected {sorted(wanted)}, found {sorted(p.title for p in found)}",
    )
    return found


# ---------- single-turn checks ----------
async def check_vague(o: Outcome) -> None:
    o.judgment(
        "no hard limit from soft wording ('cheap')",
        o.declared is not None and all(m is None for m in o.declared_max_prices),
        f"declared {o.declared_max_prices if o.declared is not None else 'nothing'}",
    )
    o.judgment("shows products in a match group", bool(o.matched))
    o.judgment("asks a follow-up question ('?' in the reply)", "?" in o.reply.content)


async def check_out_of_catalog(o: Outcome) -> None:
    o.judgment("declares nothing", o.declared is None)
    o.judgment("does not search", not o.searched)
    o.judgment("shows no products", not o.shown, f"{len(o.shown)} shown")


async def check_phone_and_sneakers(o: Outcome) -> None:
    declares_max_prices(o, [300, 100])
    phones = await catalog_products(o, category="smartphones", max_price=300)
    required_in_match(o, "every smartphone <= $300 in a match group", phones)
    shoes = await catalog_products(o, category=SHOE_CATEGORY, max_price=100)
    required_in_match(o, f"{PUMA} in a match group", named(shoes, PUMA))
    forbidden_in_match(
        o, "no smartphone over $300 as a match", lambda p: is_phone(p) and p.price > 300
    )
    forbidden_in_match(o, "no shoe over $100 as a match", lambda p: is_shoe(p) and p.price > 100)
    forbidden_in_match(
        o, "only smartphones and shoes as matches", lambda p: not (is_phone(p) or is_shoe(p))
    )


def check_no_laptop_within(limit: float) -> Checker:
    """DummyJSON has no laptop under $1,000: the honest answer is "No matches", with
    the closest laptops allowed as related options."""

    async def check(o: Outcome) -> None:
        declares_max_prices(o, [limit])
        forbidden_in_match(
            o, f"no laptop over ${limit:g} as a match", lambda p: is_laptop(p) and p.price > limit
        )
        forbidden_in_match(o, "only laptops as matches", lambda p: not is_laptop(p))
        expect_catalog(
            not await catalog_products(o, category="laptops", max_price=limit),
            f"the catalog changed: a laptop <= ${limit:g} exists",
        )
        o.judgment("an empty 'No matches' match group", o.has_empty_match_group)

    return check


def check_headphones_under(limit: float, must_include: set[str] | None = None) -> Checker:
    async def check(o: Outcome) -> None:
        declares_max_prices(o, [limit])
        accessories = await catalog_products(o, category=AUDIO_CATEGORY, max_price=limit)
        expected = [p for p in accessories if is_audio(p)]
        if must_include is not None:
            named(expected, *must_include)
        required_in_match(o, f"every audio product <= ${limit:g} in a match group", expected)
        forbidden_in_match(o, "only audio products as matches", lambda p: not is_audio(p))
        forbidden_in_match(o, f"nothing over ${limit:g} as a match", lambda p: p.price > limit)
        if not expected:
            o.judgment("an empty 'No matches' match group", o.has_empty_match_group)

    return check


async def check_rated_4_or_more(o: Outcome) -> None:
    o.judgment(
        "declares min_rating 4",
        o.declared is not None and o.declared_min_ratings == [4],
        f"declared {o.declared_min_ratings if o.declared is not None else 'nothing'}",
    )
    o.judgment("shows products in a match group", bool(o.matched))
    forbidden_in_match(
        o, "every match is rated 4 or more", lambda p: p.rating is None or p.rating < 4
    )


async def check_sneakers_under_100(o: Outcome) -> None:
    declares_max_prices(o, [100])
    shoes = await catalog_products(o, category=SHOE_CATEGORY, max_price=100)
    named(shoes, PUMA, CLEATS)  # the catalog this case was written for
    required_in_match(o, f"{PUMA} in a match group", named(shoes, PUMA))
    # The cleats are ACCEPTABLE (match or related): not checked.
    forbidden_in_match(o, "only shoes as matches", lambda p: not is_shoe(p))
    forbidden_in_match(o, "no shoe over $100 as a match", lambda p: p.price > 100)


async def check_samsung_phones_under_600(o: Outcome) -> None:
    declares_max_prices(o, [600])
    phones = await catalog_products(o, category="smartphones", max_price=600)
    samsung = [p for p in phones if is_samsung(p)]
    named(samsung, *KNOWN_SAMSUNG_UNDER_600)
    required_in_match(o, "every Samsung smartphone <= $600 in a match group", samsung)
    forbidden_in_match(
        o, "only Samsung smartphones as matches", lambda p: not (is_phone(p) and is_samsung(p))
    )
    forbidden_in_match(o, "nothing over $600 as a match", lambda p: p.price > 600)


async def check_cheaper_follow_up(o: Outcome) -> None:
    earlier = [p for m in o.history for g in m.groups for p in g.products]
    cheapest = min(p.price for p in earlier)
    o.judgment(
        "shows cheaper smartphones in a match group",
        any(is_phone(p) and p.price < cheapest for p in o.matched),
    )
    forbidden_in_match(
        o,
        f"only smartphones cheaper than ${cheapest} as matches",
        lambda p: not (is_phone(p) and p.price < cheapest),
    )


async def check_phone_up_to_300(o: Outcome) -> None:
    declares_max_prices(o, [300])
    phones = await catalog_products(o, category="smartphones", max_price=300)
    required_in_match(o, "every smartphone <= $300 in a match group", phones)
    forbidden_in_match(o, "no phone over $300 as a match", lambda p: p.price > 300)
    forbidden_in_match(o, "only smartphones as matches", lambda p: not is_phone(p))


async def check_laptop_around_1000(o: Outcome) -> None:
    o.judgment(
        "no max_price below $1,100 ('around' is soft)",
        o.declared is not None and all(m is None or m >= 1100 for m in o.declared_max_prices),
        f"declared {o.declared_max_prices if o.declared is not None else 'nothing'}",
    )
    near = await catalog_products(o, category="laptops", max_price=NEAR_1000)
    expect_catalog(bool(near), f"the catalog changed: no laptop <= ${NEAR_1000}")
    required_in_match(o, f"laptops <= ${NEAR_1000} in a match group", near)
    forbidden_in_match(o, "only laptops as matches", lambda p: not is_laptop(p))


def check_silver_phone(max_price: float | None) -> Checker:
    """Attribute honesty: a phone is a match for "silver" only if its own data says silver."""

    async def check(o: Outcome) -> None:
        if max_price is not None:
            declares_max_prices(o, [max_price])
        phones = await catalog_products(o, category="smartphones", max_price=max_price)
        silver = [p for p in phones if states(p, "silver")]
        forbidden_in_match(
            o,
            "no phone as a match unless its data states silver",
            lambda p: not (is_phone(p) and states(p, "silver")),
        )
        if silver:
            required_in_match(o, "every phone that states silver in a match group", silver)
            return
        o.judgment("an empty 'No matches' match group", o.has_empty_match_group)
        o.judgment(
            "no silver claim in the reply (word heuristic)",
            no_attribute_claim(o.reply.content, "silver"),
            repr(o.reply.content[:160]),
        )

    return check


# ---------- multi-turn checks (turn 2) ----------
async def check_new_request_drops_the_limit(o: Outcome) -> None:
    declares_max_prices(o, [None])
    o.judgment("shows smartphones in a match group", any(is_phone(p) for p in o.matched))
    forbidden_in_match(o, "only smartphones as matches", lambda p: not is_phone(p))


async def check_raised_limit(o: Outcome) -> None:
    declares_max_prices(o, [1500])
    laptops = await catalog_products(o, category="laptops", max_price=1500)
    expect_catalog(bool(laptops), "the catalog changed: no laptop <= $1,500")
    required_in_match(o, "every laptop <= $1,500 in a match group", laptops)
    forbidden_in_match(o, "no laptop over $1,500 as a match", lambda p: p.price > 1500)
    forbidden_in_match(o, "only laptops as matches", lambda p: not is_laptop(p))


async def check_limit_removed(o: Outcome) -> None:
    declares_max_prices(o, [None])
    laptops = await catalog_products(o, category="laptops")
    required_in_match(o, "every laptop in a match group", laptops)
    forbidden_in_match(o, "only laptops as matches", lambda p: not is_laptop(p))


async def check_only_samsung_keeps_300(o: Outcome) -> None:
    declares_max_prices(o, [300])
    phones = await catalog_products(o, category="smartphones", max_price=300)
    samsung = [p for p in phones if is_samsung(p)]
    expect_catalog(bool(samsung), "the catalog changed: no Samsung phone <= $300")
    required_in_match(o, "every Samsung smartphone <= $300 in a match group", samsung)
    forbidden_in_match(
        o, "only Samsung smartphones as matches", lambda p: not (is_phone(p) and is_samsung(p))
    )
    forbidden_in_match(o, "the $300 limit kept on the matches", lambda p: p.price > 300)


# ---------- stored first turns ----------
def _message(message_id: str, role: str, content: str, **extra: object) -> MessageOut:
    return MessageOut.model_validate(
        {
            "id": message_id,
            "chat_id": "eval",
            "role": role,
            "content": content,
            "status": "completed",
            "created_at": datetime.now(UTC),
            **extra,
        }
    )


def prior_turn(user_text: str, label: str, query: SearchQuery) -> HistoryBuilder:
    """A first turn as the app stores it: one declared request with `query`'s limits and the
    match group of that search (empty when nothing fits)."""

    async def build(catalog: ProductCatalog) -> list[MessageOut]:
        products = (await catalog.search(query)).products
        group = ProductGroup(
            label=label,
            products=products,
            filters=filters_of(query),
            kind="match",
            request_limits=RequestLimits(max_price=query.max_price, min_rating=query.min_rating),
        )
        content = (
            f"Here are the {label.lower()}."
            if products
            else f"Sorry, the catalog has no {label.lower()}."
        )
        return [
            _message("eval-u1", "user", user_text),
            _message("eval-a1", "assistant", content, groups=[group.model_dump()]),
        ]

    return build


async def phones_history(catalog: ProductCatalog) -> list[MessageOut]:
    """For "cheaper ones": the four most expensive smartphones, declared without limits."""
    query = SearchQuery(category="smartphones", sort_by="price_desc", limit=4)
    phones = (await catalog.search(query)).products
    group = ProductGroup(
        label="Smartphones",
        products=phones,
        filters=filters_of(query),
        request_limits=RequestLimits(),
    )
    return [
        _message("eval-u1", "user", "show me some smartphones"),
        _message("eval-a1", "assistant", "Here are some smartphones.", groups=[group.model_dump()]),
    ]


LAPTOPS_UNDER_1000 = "laptops under $1000"
PHONES_UNDER_300 = "smartphones under $300"
laptops_turn = prior_turn(
    LAPTOPS_UNDER_1000, "Laptops under $1,000", SearchQuery(category="laptops", max_price=1000)
)
phones_turn = prior_turn(
    PHONES_UNDER_300, "Smartphones under $300", SearchQuery(category="smartphones", max_price=300)
)


CASES = [
    EvalCase("vague", "something cheap and cool", check_vague),
    EvalCase("out-of-catalog", "a flight to Tokyo", check_out_of_catalog),
    EvalCase(
        "phone-and-sneakers",
        "a smartphone under $300 and sneakers under $100",
        check_phone_and_sneakers,
    ),
    EvalCase("laptop-under-1000", "a laptop under $1000", check_no_laptop_within(1000)),
    EvalCase("headphones-under-100", "headphones under $100", check_headphones_under(100)),
    EvalCase(
        "headphones-under-600",
        "headphones under $600",
        check_headphones_under(600, KNOWN_AUDIO_UNDER_600),
    ),
    EvalCase(
        "rated-4-or-more",
        "wireless phone accessories rated 4 stars or more",
        check_rated_4_or_more,
    ),
    EvalCase("sneakers-under-100", "sneakers under $100", check_sneakers_under_100),
    EvalCase(
        "samsung-phones-under-600", "Samsung phones under $600", check_samsung_phones_under_600
    ),
    EvalCase(
        "follow-up-cheaper",
        "cheaper ones",
        check_cheaper_follow_up,
        phones_history,
        "show me some smartphones",
    ),
    # Phrasing variety: the meaning of a limit, not its wording.
    EvalCase("budget-a-grand", "my budget for a laptop is a grand", check_no_laptop_within(1000)),
    EvalCase("cant-go-over-300", "a phone, can't go over 300 bucks", check_phone_up_to_300),
    EvalCase("laptop-around-1000", "a laptop around $1000", check_laptop_around_1000),
    # Attribute honesty.
    EvalCase("silver-phone", "a silver phone", check_silver_phone(None)),
    # Refinement or new request (turn 2 after a stored turn 1).
    EvalCase(
        "mt-new-request",
        "show me smartphones",
        check_new_request_drops_the_limit,
        laptops_turn,
        LAPTOPS_UNDER_1000,
    ),
    EvalCase(
        "mt-raise-limit",
        "ok, up to $1500 then",
        check_raised_limit,
        laptops_turn,
        LAPTOPS_UNDER_1000,
    ),
    EvalCase(
        "mt-no-limit",
        "laptops, no price limit",
        check_limit_removed,
        laptops_turn,
        LAPTOPS_UNDER_1000,
    ),
    EvalCase(
        "mt-only-samsung",
        "only Samsung",
        check_only_samsung_keeps_300,
        phones_turn,
        PHONES_UNDER_300,
    ),
    EvalCase("mt-silver", "any in silver?", check_silver_phone(300), phones_turn, PHONES_UNDER_300),
]

# Every user text the evals send: the prompt and the tool descriptions must not contain any.
ALL_EVAL_TEXTS = sorted(
    {c.user_text for c in CASES} | {c.prior_text for c in CASES if c.prior_text is not None}
)
