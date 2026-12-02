"""`ProductCatalogContract` against `DummyJsonCatalog`, with respx serving recorded responses."""

import pytest

from app.catalog import DummyJsonCatalog
from app.contracts.protocols import ProductCatalog
from tests.contracts.catalog_contract import ProductCatalogContract


class TestDummyJsonCatalog(ProductCatalogContract):
    @pytest.fixture
    def catalog(self, catalog: DummyJsonCatalog) -> ProductCatalog:  # the conftest fixture
        return catalog

    @pytest.fixture
    def sample_category(self) -> str:
        # 16 real products: more than 8, and they fit in one search (≤ 30).
        return "smartphones"

    @pytest.fixture
    def keyword_pair(self) -> tuple[str, str]:
        # Real DummyJSON search: "headphones" finds only 101 (AirPods Max); "earphones" finds
        # only 107 (Beats Flex). Together they must give [101, 107].
        return ("headphones", "earphones")
