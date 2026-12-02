"""The keyword rule for a category search, shared by every
`ProductCatalog` so the real catalog and the fake rank products the same way.

Inside a category, keywords never remove a product: they only put the products that mention
one of them first. A product mentions a keyword when a word of 3+ letters of it, or that
word's other grammatical number, appears (case-insensitive substring) in the title,
description, brand or tags. The category slug is not searched.
"""

import re
from collections.abc import Iterable, Sequence

from app.contracts.schemas import ProductCard

_WORD_RE = re.compile(r"[a-z0-9]+")
MIN_WORD_LENGTH = 3
_SIBILANT_PLURALS = ("ches", "shes", "sses", "xes")  # watches, brushes, glasses, boxes
_NOT_PLURAL_S = ("ss", "us", "is")  # glass, cactus, analysis
_VOWELS = "aeiou"


def keyword_words(keywords: Iterable[str]) -> list[str]:
    """Lower-case words of 3+ characters from all keywords, in order, without duplicates."""
    words = (
        word
        for keyword in keywords
        for word in _WORD_RE.findall(keyword.lower())
        if len(word) >= MIN_WORD_LENGTH
    )
    return list(dict.fromkeys(words))


def word_forms(word: str) -> tuple[str, ...]:
    """The word plus its other number, by the regular English plural rules.

    Matching is by substring, so a singular form also finds its plural ("sneaker" is in
    "sneakers"). A plural keyword therefore adds its singular ("sneakers" → "sneaker",
    "watches" → "watch", "accessories" → "accessory"), and a singular ending in a consonant
    + "y" adds its "-ies" plural ("accessory" → "accessories"). Forms shorter than 3 letters
    are not added. Irregular plurals ("knife"/"knives") are not covered.
    """
    forms = [word]
    if word.endswith("ies") and len(word) > MIN_WORD_LENGTH + 1:
        forms += [word[:-3] + "y", word[:-1]]  # accessories → accessory; cookies → cookie
    elif word.endswith(_SIBILANT_PLURALS):
        forms.append(word[:-2])
    elif word.endswith("s") and not word.endswith(_NOT_PLURAL_S):
        forms.append(word[:-1])
    elif word.endswith("y") and len(word) > 2 and word[-2] not in _VOWELS:
        forms.append(word[:-1] + "ies")
    return tuple(dict.fromkeys(form for form in forms if len(form) >= MIN_WORD_LENGTH))


def mentions_any(words: Sequence[str], fields: Iterable[str]) -> bool:
    """True when any form of any word appears (case-insensitive substring) in the fields."""
    haystack = " ".join(fields).lower()
    return any(form in haystack for word in words for form in word_forms(word))


def searchable_fields(product: ProductCard) -> list[str]:
    """What a keyword is matched against inside a category (not the category slug)."""
    return [product.title, product.description, product.brand or "", *product.tags]


def rank_by_keywords(
    products: Sequence[ProductCard], keywords: Iterable[str]
) -> tuple[list[ProductCard], set[int]]:
    """Products that mention a keyword first, then the rest, both in their input order.
    Returns the ranked list and the ids of the products that mention a keyword. Nothing is
    removed; without a keyword word of 3+ letters the order is unchanged and no id matches."""
    words = keyword_words(keywords)
    if not words:
        return list(products), set()
    matched = [p for p in products if mentions_any(words, searchable_fields(p))]
    matched_ids = {p.id for p in matched}
    rest = [p for p in products if p.id not in matched_ids]
    return matched + rest, matched_ids
