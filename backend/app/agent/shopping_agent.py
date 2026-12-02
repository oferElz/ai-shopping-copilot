"""`ToolLoopShoppingAgent`: the model reads the request, our code decides what runs.

Provider-neutral: it knows only `LlmClient` and `ProductCatalog`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from app.agent.history import conversation_for_turn
from app.agent.prompts import build_system_prompt
from app.agent.tools import AgentTool, TurnContext, cap_reply, default_tools, error_result
from app.config import Settings
from app.contracts.errors import LlmUnavailable
from app.contracts.protocols import LlmClient, ProductCatalog
from app.contracts.schemas import (
    AgentReply,
    LlmMessage,
    MessageOut,
    ToolCall,
    ToolCallRecord,
    ToolResult,
)

logger = logging.getLogger(__name__)


@runtime_checkable
class TurnScopedLlmClient(Protocol):
    """An `LlmClient` that keeps state between the steps of one turn (Gemini's thought
    signatures) hands out a fresh client per turn. The agent opens one in every `respond`
    and drops it at the end, so that state never outlives its turn or reaches another chat."""

    def start_turn(self) -> LlmClient: ...


class ToolLoopShoppingAgent:
    def __init__(
        self,
        llm: LlmClient,
        catalog: ProductCatalog,
        settings: Settings,
        tools: Sequence[AgentTool] | None = None,
    ) -> None:
        self._llm = llm
        self._catalog = catalog
        self._max_steps = settings.agent_max_steps
        self._max_searches = settings.agent_max_searches
        self._result_limit = settings.search_result_limit
        self._tools: dict[str, AgentTool] = {
            tool.name: tool for tool in (tools if tools is not None else default_tools())
        }

    async def respond(self, *, history: list[MessageOut], user_text: str) -> AgentReply:
        categories = await self._catalog.list_categories()
        specs = [tool.spec(categories) for tool in self._tools.values()]
        system = build_system_prompt(categories)
        messages = conversation_for_turn(history, user_text)
        llm = self._llm.start_turn() if isinstance(self._llm, TurnScopedLlmClient) else self._llm

        ctx = TurnContext(
            catalog=self._catalog,
            categories=list(categories),
            max_searches=self._max_searches,
            result_limit=self._result_limit,
        )
        trace: list[ToolCallRecord] = []

        for step in range(1, self._max_steps + 1):
            response = await llm.generate(system=system, messages=messages, tools=specs)

            if not response.tool_calls:
                text = (response.text or "").strip()
                if not text:
                    raise LlmUnavailable("The assistant sent an empty reply. Please try again.")
                return AgentReply(content=text, tool_calls=trace)

            trace.extend(
                ToolCallRecord(name=call.name, arguments=dict(call.arguments))
                for call in response.tool_calls
            )
            results = await self._run_calls(response.tool_calls, ctx)
            messages.append(
                LlmMessage(role="assistant", text=response.text, tool_calls=response.tool_calls)
            )
            messages.append(LlmMessage(role="tool", tool_results=results))

            if ctx.final is not None:
                return AgentReply(
                    content=ctx.final.content, groups=ctx.final.groups, tool_calls=trace
                )
            if ctx.cap_hit:
                logger.info("agent: search cap (%d) reached at step %d", self._max_searches, step)
                return _cap_ending(ctx, trace)

        logger.info("agent: step cap (%d) reached", self._max_steps)
        return _cap_ending(ctx, trace)

    async def _run_calls(self, calls: list[ToolCall], ctx: TurnContext) -> list[ToolResult]:
        """Runs one response's tool calls in three phases. Tools that set up the turn
        (`runs_first`: declare_requests) run first, in order, so the searches of the same
        response see the declaration. Then the tools that don't end the turn run
        concurrently. The ones that may end it run last, in order, so they see this
        response's search results. Results come back in call order.

        If a concurrent call fails (e.g. `CatalogUnavailable`), the others still finish
        first, so no search keeps running after the turn has failed. Then the first failure,
        in call order, is raised."""
        results: dict[int, ToolResult] = {}
        first: list[tuple[int, AgentTool, ToolCall]] = []
        concurrent: list[tuple[int, AgentTool, ToolCall]] = []
        terminal: list[tuple[int, AgentTool, ToolCall]] = []
        for index, call in enumerate(calls):
            tool = self._tools.get(call.name)
            if tool is None:
                logger.warning("agent: model called unknown tool %r", call.name)
                results[index] = error_result(call, f"Unknown tool {call.name!r}.")
            elif tool.runs_first:
                first.append((index, tool, call))
            elif tool.ends_turn:
                terminal.append((index, tool, call))
            else:
                concurrent.append((index, tool, call))

        for index, tool, call in first:
            results[index] = await tool.run(call, ctx)

        outputs = await asyncio.gather(
            *(tool.run(call, ctx) for _, tool, call in concurrent), return_exceptions=True
        )
        for (index, _, _), output in zip(concurrent, outputs, strict=True):
            if isinstance(output, BaseException):
                raise output
            results[index] = output

        for index, tool, call in terminal:
            if ctx.final is not None:
                results[index] = error_result(call, "The turn already ended.")
            else:
                results[index] = await tool.run(call, ctx)

        return [results[index] for index in range(len(calls))]


def _cap_ending(ctx: TurnContext, trace: list[ToolCallRecord]) -> AgentReply:
    """At a cap the server ends the turn itself (never with products): `cap_reply` decides
    between "No matches" groups and "couldn't finish" without groups."""
    final = cap_reply(ctx)
    return AgentReply(content=final.content, groups=final.groups, tool_calls=trace)
