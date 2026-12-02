"""`ChatRepositoryContract`: behavior every `ChatRepository` must have.

Subclass it in a `test_*.py` file and override the `repo` fixture (sync or async).
"""

import pytest

from app.contracts.errors import ChatNotFound
from app.contracts.protocols import ChatRepository
from app.contracts.schemas import MessageRole, ProductCard, ProductGroup, SearchFilters

UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"


def sample_groups() -> list[ProductGroup]:
    return [
        ProductGroup(
            label="Headphones under $600",
            products=[
                ProductCard(
                    id=101,
                    title="Apple AirPods Max Silver",
                    description="Premium over-ear headphones.",
                    price=549.99,
                    thumbnail="https://cdn.dummyjson.com/x/thumbnail.webp",
                    category="mobile-accessories",
                    brand="Apple",
                    rating=3.47,
                    tags=["electronics", "over-ear headphones"],
                ),
                ProductCard(
                    id=16,
                    title="Apple",
                    description="Fresh and crisp apples.",
                    price=1.99,
                    thumbnail="https://cdn.dummyjson.com/y/thumbnail.webp",
                    category="groceries",
                    brand=None,
                    rating=None,
                ),
            ],
            filters=SearchFilters(
                category="mobile-accessories", max_price=600, min_rating=3, sort_by="price_desc"
            ),
        ),
        ProductGroup(
            label="Laptops under $1,000",
            products=[],
            filters=SearchFilters(keywords=["laptop", "notebook"], max_price=1000),
        ),
    ]


class ChatRepositoryContract:
    @pytest.fixture
    def repo(self) -> ChatRepository:
        raise NotImplementedError

    async def test_create_then_list(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        assert chat.title == "New chat"
        assert chat.id
        assert chat.created_at.tzinfo is not None
        assert chat.updated_at.tzinfo is not None
        chats = await repo.list_chats()
        assert [c.id for c in chats] == [chat.id]
        assert chats[0].title == "New chat"

    async def test_new_chat_has_no_messages(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        detail = await repo.get_chat(chat.id)
        assert detail.id == chat.id
        assert detail.messages == []

    async def test_list_newest_first(self, repo: ChatRepository) -> None:
        first = await repo.create_chat("first")
        second = await repo.create_chat("second")
        assert [c.id for c in await repo.list_chats()] == [second.id, first.id]

    async def test_add_message_moves_chat_to_top(self, repo: ChatRepository) -> None:
        first = await repo.create_chat("first")
        second = await repo.create_chat("second")
        await repo.add_message(first.id, role="user", content="hi", status="completed")
        chats = await repo.list_chats()
        assert [c.id for c in chats] == [first.id, second.id]
        assert chats[0].updated_at > first.updated_at

    async def test_update_message_moves_chat_to_top(self, repo: ChatRepository) -> None:
        first = await repo.create_chat("first")
        msg = await repo.add_message(first.id, role="assistant", content="", status="pending")
        second = await repo.create_chat("second")
        await repo.update_message(msg.id, status="completed", content="done")
        assert [c.id for c in await repo.list_chats()] == [first.id, second.id]

    async def test_get_unknown_chat_raises(self, repo: ChatRepository) -> None:
        with pytest.raises(ChatNotFound):
            await repo.get_chat(UNKNOWN_ID)

    async def test_add_message_to_unknown_chat_raises(self, repo: ChatRepository) -> None:
        with pytest.raises(ChatNotFound):
            await repo.add_message(
                UNKNOWN_ID,
                role="user",
                content="hi",
                status="completed",
            )

    async def test_add_message_fields(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        msg = await repo.add_message(
            chat.id, role="assistant", content="", status="failed", error_code="rate_limited"
        )
        assert msg.id
        assert msg.chat_id == chat.id
        assert msg.role == "assistant"
        assert msg.content == ""
        assert msg.status == "failed"
        assert msg.groups == []
        assert msg.error_code == "rate_limited"
        assert msg.created_at.tzinfo is not None

    async def test_add_exchange_saves_user_message_and_pending_reply(
        self, repo: ChatRepository
    ) -> None:
        chat = await repo.create_chat("New chat")
        user, assistant = await repo.add_exchange(chat.id, "headphones under $100")
        assert (user.role, user.status, user.content) == (
            "user",
            "completed",
            "headphones under $100",
        )
        assert (assistant.role, assistant.status, assistant.content) == ("assistant", "pending", "")
        for message in (user, assistant):
            assert message.chat_id == chat.id
            assert message.groups == []
            assert message.error_code is None
            assert message.created_at.tzinfo is not None
        assert user.id != assistant.id
        stored = (await repo.get_chat(chat.id)).messages
        assert [m.model_dump() for m in stored] == [user.model_dump(), assistant.model_dump()]

    async def test_add_exchange_comes_after_earlier_messages(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        first = await repo.add_message(chat.id, role="user", content="a", status="completed")
        second = await repo.add_message(chat.id, role="assistant", content="b", status="completed")
        user, assistant = await repo.add_exchange(chat.id, "c")
        detail = await repo.get_chat(chat.id)
        assert [m.id for m in detail.messages] == [first.id, second.id, user.id, assistant.id]

    async def test_add_exchange_moves_chat_to_top(self, repo: ChatRepository) -> None:
        first = await repo.create_chat("first")
        second = await repo.create_chat("second")
        await repo.add_exchange(first.id, "hi")
        chats = await repo.list_chats()
        assert [c.id for c in chats] == [first.id, second.id]
        assert chats[0].updated_at > first.updated_at

    async def test_add_exchange_to_unknown_chat_saves_nothing(self, repo: ChatRepository) -> None:
        other = await repo.create_chat("other")
        with pytest.raises(ChatNotFound):
            await repo.add_exchange(UNKNOWN_ID, "hi")
        assert (await repo.get_chat(other.id)).messages == []
        # No pending reply was left behind anywhere.
        assert await repo.fail_pending_messages() == 0

    async def test_add_exchange_reply_can_be_completed(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        _, assistant = await repo.add_exchange(chat.id, "headphones")
        done = await repo.update_message(
            assistant.id, status="completed", content="Here you go", groups=sample_groups()
        )
        assert done.status == "completed"
        stored = (await repo.get_chat(chat.id)).messages[1]
        assert stored.model_dump() == done.model_dump()

    async def test_groups_round_trip(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        groups = sample_groups()
        msg = await repo.add_message(
            chat.id, role="assistant", content="Here you go", status="completed", groups=groups
        )
        assert msg.groups == groups
        stored = (await repo.get_chat(chat.id)).messages[0]
        assert stored.groups == groups
        assert stored.model_dump() == msg.model_dump()

    async def test_messages_oldest_first(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        ids = []
        for i in range(5):
            role: MessageRole = "user" if i % 2 == 0 else "assistant"
            msg = await repo.add_message(chat.id, role=role, content=f"m{i}", status="completed")
            ids.append(msg.id)
        detail = await repo.get_chat(chat.id)
        assert [m.id for m in detail.messages] == ids
        assert [m.content for m in detail.messages] == [f"m{i}" for i in range(5)]

    async def test_messages_stay_in_their_chat(self, repo: ChatRepository) -> None:
        a = await repo.create_chat("a")
        b = await repo.create_chat("b")
        await repo.add_message(a.id, role="user", content="in a", status="completed")
        assert (await repo.get_chat(b.id)).messages == []

    async def test_update_message_changes_only_given_fields(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        msg = await repo.add_message(
            chat.id, role="assistant", content="", status="pending", groups=sample_groups()
        )
        updated = await repo.update_message(msg.id, content="Found these")
        assert updated.content == "Found these"
        assert updated.status == "pending"
        assert updated.groups == sample_groups()
        assert updated.error_code is None
        assert updated.id == msg.id
        assert updated.role == "assistant"
        assert updated.created_at == msg.created_at

        updated = await repo.update_message(msg.id, status="failed", error_code="llm_unavailable")
        assert updated.content == "Found these"
        assert updated.status == "failed"
        assert updated.error_code == "llm_unavailable"
        assert updated.groups == sample_groups()

        updated = await repo.update_message(msg.id, groups=[])
        assert updated.groups == []
        assert updated.status == "failed"

        stored = (await repo.get_chat(chat.id)).messages[0]
        assert stored.model_dump() == updated.model_dump()

    async def test_clear_error(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        msg = await repo.add_message(
            chat.id, role="assistant", content="", status="failed", error_code="rate_limited"
        )
        kept = await repo.update_message(msg.id, status="pending")
        assert kept.error_code == "rate_limited"
        cleared = await repo.update_message(msg.id, status="pending", clear_error=True)
        assert cleared.status == "pending"
        assert cleared.error_code is None
        assert (await repo.get_chat(chat.id)).messages[0].error_code is None

    async def test_update_unknown_message_raises_lookup_error(self, repo: ChatRepository) -> None:
        with pytest.raises(LookupError):
            await repo.update_message(UNKNOWN_ID, content="x")

    async def test_rename_chat(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        await repo.rename_chat(chat.id, "Laptops under $1,000")
        assert (await repo.get_chat(chat.id)).title == "Laptops under $1,000"
        assert (await repo.list_chats())[0].title == "Laptops under $1,000"

    async def test_rename_unknown_chat_raises(self, repo: ChatRepository) -> None:
        with pytest.raises(ChatNotFound):
            await repo.rename_chat(UNKNOWN_ID, "x")

    async def test_fail_pending_messages(self, repo: ChatRepository) -> None:
        a = await repo.create_chat("a")
        b = await repo.create_chat("b")
        done = await repo.add_message(a.id, role="user", content="hi", status="completed")
        p1 = await repo.add_message(a.id, role="assistant", content="", status="pending")
        p2 = await repo.add_message(b.id, role="assistant", content="", status="pending")
        assert await repo.fail_pending_messages() == 2

        by_id = {m.id: m for c in (a, b) for m in (await repo.get_chat(c.id)).messages}
        assert by_id[done.id].status == "completed"
        assert by_id[done.id].error_code is None
        for pending in (p1, p2):
            assert by_id[pending.id].status == "failed"
            assert by_id[pending.id].error_code == "interrupted"

        assert await repo.fail_pending_messages() == 0

    async def test_returned_objects_are_copies(self, repo: ChatRepository) -> None:
        chat = await repo.create_chat("New chat")
        msg = await repo.add_message(
            chat.id, role="assistant", content="x", status="completed", groups=sample_groups()
        )
        msg.content = "changed"
        msg.groups[0].products.clear()
        detail = await repo.get_chat(chat.id)
        detail.messages[0].groups.clear()
        detail.title = "changed"
        fresh = await repo.get_chat(chat.id)
        assert fresh.title == "New chat"
        assert fresh.messages[0].content == "x"
        assert fresh.messages[0].groups == sample_groups()
