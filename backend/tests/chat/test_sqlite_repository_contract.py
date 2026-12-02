"""The shared `ChatRepositoryContract` against `SqliteChatRepository` (fresh DB per test)."""

import pytest

from app.contracts.protocols import ChatRepository
from app.persistence.storage import StorageInitResult
from tests.contracts.repository_contract import ChatRepositoryContract


class TestSqliteChatRepository(ChatRepositoryContract):
    @pytest.fixture
    def repo(self, storage: StorageInitResult) -> ChatRepository:
        return storage.repository
