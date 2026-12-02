"""Shopping agent: the tool loop and the Gemini client."""

from typing import TYPE_CHECKING

from app.agent.gemini_client import GeminiLlmClient
from app.agent.shopping_agent import ToolLoopShoppingAgent

__all__ = ["GeminiLlmClient", "ToolLoopShoppingAgent"]

if TYPE_CHECKING:
    from app.agent.shopping_agent import TurnScopedLlmClient
    from app.config import Settings
    from app.contracts.protocols import LlmClient, ProductCatalog, ShoppingAgent

    def _static_protocol_checks(settings: Settings, catalog: ProductCatalog) -> None:
        """Lets mypy prove the classes match the protocols. Never run."""
        gemini = GeminiLlmClient(settings)
        llm: LlmClient = gemini
        _scoped: TurnScopedLlmClient = gemini
        _turn: LlmClient = gemini.start_turn()
        _agent: ShoppingAgent = ToolLoopShoppingAgent(llm, catalog, settings)
