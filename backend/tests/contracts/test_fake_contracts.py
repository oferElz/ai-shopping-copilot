"""Run the contract suites against the fakes from `app.testing`."""

import pytest

from app.contracts.protocols import ChatRepository, ProductCatalog
from app.testing.fakes import FakeCatalog, InMemoryChatRepository
from tests.contracts.catalog_contract import ProductCatalogContract
from tests.contracts.repository_contract import ChatRepositoryContract


class TestInMemoryChatRepository(ChatRepositoryContract):
    @pytest.fixture
    def repo(self) -> ChatRepository:
        return InMemoryChatRepository()


class TestFakeCatalog(ProductCatalogContract):
    @pytest.fixture
    def catalog(self) -> ProductCatalog:
        return FakeCatalog()

    @pytest.fixture
    def sample_category(self) -> str:
        # Holds the fixture product without a rating, so the missing-rating rule is exercised.
        return "mobile-accessories"

    @pytest.fixture
    def keyword_pair(self) -> tuple[str, str]:
        # "apple" finds 101, 100, 104, 78, 123, 16; "earphones" finds 100 (shared) and 107 (new).
        return ("apple", "earphones")
