"""Route dependencies: build `ChatService` from the container.

`ChatService` holds the per-chat locks and the replies in progress, which only
work if every request shares them. So one service is built per app, kept on `app.state`, and
rebuilt only when the app's container changes (each lifespan of `create_app()` builds a new
container).
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from app.services.chat_service import ChatService
from app.wiring import Container, get_container

ContainerDep = Annotated[Container, Depends(get_container)]


@dataclass(frozen=True, eq=False)
class _AppChatService:
    container: Container
    service: ChatService


def get_chat_service(request: Request, container: ContainerDep) -> ChatService:
    state = request.app.state
    current = getattr(state, "chat_service", None)
    if not isinstance(current, _AppChatService) or current.container is not container:
        service = ChatService(container.repository, container.agent, container.settings)
        current = _AppChatService(container, service)
        state.chat_service = current
    return current.service


ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]
