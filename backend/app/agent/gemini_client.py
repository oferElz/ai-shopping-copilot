"""`GeminiLlmClient`: the `LlmClient` for the Gemini API (`google-genai`, async).

Automatic function calling is off: our loop runs the tools. The conversion to and from the SDK
types is done by pure functions so it can be tested without a network:
`to_function_declarations`, `to_gemini_contents`, `from_gemini_response`, `map_gemini_error`.
No SDK exception leaves this module.

Thought signatures: Gemini 3 models return a signature with their function calls and expect it
back on those calls in the next step of the same turn. `GeminiLlmClient.start_turn()` gives a
`GeminiTurn` that remembers them for that one turn only (the agent opens one per message), so a
signature can never outlive its turn or be sent in another chat. A direct
`GeminiLlmClient.generate` call keeps no memory between calls.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.config import Settings
from app.contracts.errors import AppError, LlmRateLimited, LlmUnavailable
from app.contracts.schemas import LlmMessage, LlmResponse, ToolCall, ToolSpec

logger = logging.getLogger(__name__)

# Ids we make up when Gemini sends a function call without one. They are never sent back
# to Gemini: results are matched to calls by order and name instead.
GENERATED_ID_PREFIX = "gen-"

_BLOCKED_FINISH_REASONS = {
    types.FinishReason.SAFETY,
    types.FinishReason.BLOCKLIST,
    types.FinishReason.PROHIBITED_CONTENT,
    types.FinishReason.SPII,
    types.FinishReason.RECITATION,
    types.FinishReason.MODEL_ARMOR,
}


def generate_call_id() -> str:
    return f"{GENERATED_ID_PREFIX}{uuid4().hex}"


@dataclass
class ParsedResponse:
    response: LlmResponse
    # call id -> thought signature. Gemini 3 models need these sent back with the calls.
    signatures: dict[str, bytes] = field(default_factory=dict)


# ---------- Pure conversion ----------
def to_function_declarations(tools: Sequence[ToolSpec]) -> list[types.FunctionDeclaration]:
    return [
        types.FunctionDeclaration(
            name=tool.name,
            description=tool.description,
            parameters_json_schema=tool.parameters,
        )
        for tool in tools
    ]


def to_gemini_contents(
    messages: Sequence[LlmMessage], signatures: Mapping[str, bytes] | None = None
) -> list[types.Content]:
    """`user` → user text; `assistant` → model text + function calls; `tool` → user
    function responses (in the same order as the calls)."""
    signatures = signatures or {}
    contents: list[types.Content] = []
    for message in messages:
        parts: list[types.Part] = []
        if message.role == "tool":
            for result in message.tool_results:
                response: dict[str, Any] = (
                    {"error": result.content} if result.is_error else {"output": result.content}
                )
                parts.append(
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=_provider_id(result.call_id),
                            name=result.name,
                            response=response,
                        )
                    )
                )
            if parts:
                contents.append(types.Content(role="user", parts=parts))
            continue

        if message.text:
            parts.append(types.Part(text=message.text))
        if message.role == "assistant":
            for call in message.tool_calls:
                parts.append(
                    types.Part(
                        function_call=types.FunctionCall(
                            id=_provider_id(call.id), name=call.name, args=dict(call.arguments)
                        ),
                        thought_signature=signatures.get(call.id),
                    )
                )
        if parts:
            role = "model" if message.role == "assistant" else "user"
            contents.append(types.Content(role=role, parts=parts))
    return contents


def from_gemini_response(
    response: types.GenerateContentResponse,
    id_factory: Callable[[], str] = generate_call_id,
) -> ParsedResponse:
    """Reads the first candidate. Blocked or empty responses raise `LlmUnavailable`."""
    if not response.candidates:
        feedback = response.prompt_feedback
        if feedback is not None and feedback.block_reason is not None:
            raise LlmUnavailable("The assistant could not answer this request.")
        raise LlmUnavailable()
    candidate = response.candidates[0]
    parts = candidate.content.parts if candidate.content and candidate.content.parts else []

    texts: list[str] = []
    calls: list[ToolCall] = []
    signatures: dict[str, bytes] = {}
    for part in parts:
        if part.function_call is not None:
            name = part.function_call.name
            if not name:
                continue
            call_id = part.function_call.id or id_factory()
            calls.append(
                ToolCall(id=call_id, name=name, arguments=dict(part.function_call.args or {}))
            )
            if part.thought_signature:
                signatures[call_id] = part.thought_signature
        elif part.text and not part.thought:
            texts.append(part.text)

    text = "".join(texts).strip() or None
    if text is None and not calls:
        if candidate.finish_reason in _BLOCKED_FINISH_REASONS:
            raise LlmUnavailable("The assistant could not answer this request.")
        logger.warning("gemini: empty response (finish_reason=%s)", candidate.finish_reason)
        raise LlmUnavailable()
    return ParsedResponse(response=LlmResponse(text=text, tool_calls=calls), signatures=signatures)


def map_gemini_error(exc: BaseException) -> AppError:
    """SDK, HTTP and timeout errors → our error types."""
    if isinstance(exc, AppError):
        return exc
    if isinstance(exc, genai_errors.APIError) and (
        exc.code == 429 or exc.status == "RESOURCE_EXHAUSTED"
    ):
        return LlmRateLimited()
    return LlmUnavailable()


def _provider_id(call_id: str) -> str | None:
    return None if call_id.startswith(GENERATED_ID_PREFIX) else call_id


# ---------- Client ----------
class GeminiLlmClient:
    def __init__(self, settings: Settings, *, client: genai.Client | None = None) -> None:
        self._model = settings.gemini_model
        self._timeout = settings.llm_timeout_seconds
        if client is None:
            if settings.gemini_api_key is None:
                raise ValueError("GEMINI_API_KEY is required when LLM_PROVIDER=gemini")
            client = genai.Client(
                api_key=settings.gemini_api_key.get_secret_value(),
                http_options=types.HttpOptions(timeout=int(self._timeout * 1000)),
            )
        self._client = client

    def start_turn(self) -> GeminiTurn:
        """A client for one turn that sends this turn's thought signatures back."""
        return GeminiTurn(self)

    async def generate(
        self, *, system: str, messages: list[LlmMessage], tools: list[ToolSpec]
    ) -> LlmResponse:
        """One call, with no memory of earlier calls. A multi-step turn uses `start_turn()`."""
        parsed = await self.call(system=system, messages=messages, tools=tools, signatures={})
        return parsed.response

    async def call(
        self,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[ToolSpec],
        signatures: Mapping[str, bytes],
    ) -> ParsedResponse:
        """The SDK call. `signatures` (call id -> thought signature) go back on the calls."""
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=(
                [types.Tool(function_declarations=to_function_declarations(tools))]
                if tools
                else None
            ),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        contents = to_gemini_contents(messages, signatures)
        try:
            async with asyncio.timeout(self._timeout):
                raw = await self._client.aio.models.generate_content(
                    model=self._model, contents=contents, config=config
                )
            return from_gemini_response(raw)
        except AppError:
            raise
        except (genai_errors.APIError, httpx.HTTPError, TimeoutError) as exc:
            # The HTTP code and status (e.g. 503 UNAVAILABLE) tell overload from quota; the
            # message is not logged (it may echo request details).
            logger.warning(
                "gemini: call failed: %s %s %s (model %s)",
                type(exc).__name__,
                getattr(exc, "code", ""),
                getattr(exc, "status", ""),
                self._model,
            )
            raise map_gemini_error(exc) from None
        except Exception as exc:
            logger.exception("gemini: unexpected error")
            raise map_gemini_error(exc) from None

    async def aclose(self) -> None:
        try:
            await self._client.aio.aclose()
        except Exception:
            logger.warning("gemini: error while closing the client", exc_info=True)


class GeminiTurn:
    """The `LlmClient` for one turn. It keeps the thought signatures of this turn's function
    calls (call id -> signature) and sends them back in the turn's later steps.

    It is made per turn and dropped with it, so it holds at most one entry per function call
    of that turn (the agent's step cap bounds the turn) and never sees another chat."""

    def __init__(self, client: GeminiLlmClient) -> None:
        self._client = client
        self._signatures: dict[str, bytes] = {}

    @property
    def signatures(self) -> Mapping[str, bytes]:
        return dict(self._signatures)

    async def generate(
        self, *, system: str, messages: list[LlmMessage], tools: list[ToolSpec]
    ) -> LlmResponse:
        parsed = await self._client.call(
            system=system, messages=messages, tools=tools, signatures=self._signatures
        )
        self._signatures.update(parsed.signatures)
        return parsed.response
