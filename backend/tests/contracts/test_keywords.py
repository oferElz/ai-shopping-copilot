"""The shared keyword rule (`app.contracts.keywords`): pure functions."""

import pytest

from app.contracts.keywords import (
    keyword_words,
    mentions_any,
    rank_by_keywords,
    searchable_fields,
    word_forms,
)
from app.contracts.schemas import ProductCard


def card(pid: int, title: str = "Item", **fields: object) -> ProductCard:
    values: dict[str, object] = {
        "id": pid,
        "title": title,
        "description": "Plain.",
        "price": 1.0,
        "thumbnail": "https://img.test/x.webp",
        "category": "cat",
    }
    values.update(fields)
    return ProductCard.model_validate(values)


def test_keyword_words_keeps_words_of_three_or_more_letters() -> None:
    assert keyword_words(["A red TV, Phone", "phone 4k case"]) == ["red", "phone", "case"]


def test_keyword_words_of_short_keywords_is_empty() -> None:
    assert keyword_words(["5g", "tv"]) == []


@pytest.mark.parametrize(
    ("word", "forms"),
    [
        ("sneakers", ("sneakers", "sneaker")),
        ("shoes", ("shoes", "shoe")),
        ("earbuds", ("earbuds", "earbud")),
        ("watches", ("watches", "watch")),
        ("glasses", ("glasses", "glass")),
        ("boxes", ("boxes", "box")),
        ("brushes", ("brushes", "brush")),
        ("accessories", ("accessories", "accessory", "accessorie")),
        ("cookies", ("cookies", "cooky", "cookie")),
        ("accessory", ("accessory", "accessories")),
        ("sneaker", ("sneaker",)),
        ("glass", ("glass",)),  # -ss is not a plural
        ("cactus", ("cactus",)),  # neither is -us
        ("toy", ("toy",)),  # vowel + y: "toys", which "toy" already finds
        ("bags", ("bags", "bag")),
        ("gps", ("gps",)),  # "gp" is shorter than 3 letters
    ],
)
def test_word_forms_cover_regular_plurals(word: str, forms: tuple[str, ...]) -> None:
    assert word_forms(word) == forms


@pytest.mark.parametrize(
    ("keyword", "text"),
    [
        ("sneakers", "an iconic basketball sneaker"),  # plural keyword, singular text
        ("sneaker", "Sports Sneakers"),  # singular keyword, plural text (substring)
        ("accessory", "phone accessories"),
        ("accessories", "a phone accessory"),
        ("watches", "a smartwatch"),
        ("PHONE", "iPhone 15"),  # case-insensitive substring
    ],
)
def test_mentions_any_ignores_singular_and_plural(keyword: str, text: str) -> None:
    assert mentions_any(keyword_words([keyword]), [text])


def test_mentions_any_is_false_without_any_form() -> None:
    assert not mentions_any(["laptops"], ["iPhone 15", "smartphones"])


def test_searchable_fields_are_title_description_brand_and_tags_not_category() -> None:
    product = card(1, "T", description="D", brand="B", tags=["x", "y"], category="shoes")
    assert searchable_fields(product) == ["T", "D", "B", "x", "y"]
    assert searchable_fields(card(2, "T")) == ["T", "Plain.", ""]


def test_rank_puts_matches_first_then_the_rest_both_in_input_order() -> None:
    products = [card(1), card(2, tags=["sneaker"]), card(3), card(4, "Trainers")]
    ranked, matched = rank_by_keywords(products, ["sneakers", "trainers"])
    assert [p.id for p in ranked] == [2, 4, 1, 3]
    assert matched == {2, 4}


def test_rank_removes_nothing_when_nothing_matches() -> None:
    products = [card(1), card(2)]
    ranked, matched = rank_by_keywords(products, ["laptop"])
    assert [p.id for p in ranked] == [1, 2]
    assert matched == set()


def test_rank_without_keyword_words_keeps_the_order() -> None:
    products = [card(1, "5g phone"), card(2)]
    ranked, matched = rank_by_keywords(products, ["5g", "tv"])
    assert [p.id for p in ranked] == [1, 2]
    assert matched == set()
