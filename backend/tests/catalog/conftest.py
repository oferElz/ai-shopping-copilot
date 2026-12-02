"""Shared fixtures: real DummyJSON responses (see `recorded.py`) served through respx."""

from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
import respx

from app.catalog import DummyJsonCatalog
from tests.catalog.recorded import SSL_CONTEXT, make_settings, recorded_dummyjson


@pytest.fixture
def dummyjson() -> Iterator[respx.MockRouter]:
    with recorded_dummyjson() as router:
        yield router


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(verify=SSL_CONTEXT) as client:
        yield client


@pytest.fixture
def catalog(dummyjson: respx.MockRouter, http: httpx.AsyncClient) -> DummyJsonCatalog:
    return DummyJsonCatalog(http, make_settings())
