"""Gemini adapter: pure conversions, id handling, error mapping. The SDK call is stubbed."""

import asyncio
import logging
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from google.genai import errors as genai_errors
from google.genai import types

from app.agent.gemini_client import (
    GENERATED_ID_PREFIX,
    GeminiLlmClient,
    from_gemini_response,
    map_gemini_error,
    to_function_declarations,
    to_gemini_contents,
)
from app.agent.tools import default_tools
from app.config import Settings
from app.contracts.errors import LlmRateLimited, LlmUnavailable
from app.contracts.schemas import LlmMessage, LlmResponse, ToolCall, ToolResult, ToolSpec

FAKE_KEY = "test-key-do-not-log-1234"


def _response(*parts: types.Part, finish: types.FinishReason = types.FinishReason.STOP) -> Any:
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=list(parts)), finish_reason=finish
            )
        ]
    )


# ---------- to_function_declarations ----------
def test_function_declarations_use_json_schema_parameters() -> None:
    specs = [tool.spec(["laptops", "smartphones"]) for tool in default_tools()]

    declarations = to_function_declarations(specs)

    assert [d.name for d in declarations] == [
        "declare_requests",
        "search_products",
        "show_results",
    ]
    search = declarations[1]
    assert search.description == specs[1].description
    assert search.parameters_json_schema == specs[1].parameters
    assert search.parameters is None
    schema = search.parameters_json_schema
    assert isinstance(schema, dict)
    assert schema["properties"]["category"]["enum"] == ["laptops", "smartphones"]


# ---------- to_gemini_contents ----------
def test_contents_map_roles_calls_and_results() -> None:
    messages = [
        LlmMessage(role="user", text="old question"),
        LlmMessage(role="assistant", text="old answer\n[shown: X → ids 1]"),
        LlmMessage(role="user", text="laptops and phones"),
        LlmMessage(
            role="assistant",
            tool_calls=[
                ToolCall(id="c1", name="search_products", arguments={"category": "laptops"}),
                ToolCall(id="c2", name="search_products", arguments={"keywords": ["phone"]}),
            ],
        ),
        LlmMessage(
            role="tool",
            tool_results=[
                ToolResult(call_id="c1", name="search_products", content={"count": 0}),
                ToolResult(
                    call_id="c2",
                    name="search_products",
                    content={"error": "bad"},
                    is_error=True,
                ),
            ],
        ),
    ]

    contents = to_gemini_contents(messages, {"c1": b"sig-1"})

    assert [c.role for c in contents] == ["user", "model", "user", "model", "user"]
    assert (
        contents[1].parts is not None
        and contents[1].parts[0].text == "old answer\n[shown: X → ids 1]"
    )
    calls = contents[3].parts
    assert calls is not None
    assert [p.function_call.name for p in calls if p.function_call] == ["search_products"] * 2
    assert calls[0].function_call is not None
    assert calls[0].function_call.id == "c1"
    assert calls[0].function_call.args == {"category": "laptops"}
    assert calls[0].thought_signature == b"sig-1"
    assert calls[1].thought_signature is None
    responses = contents[4].parts
    assert responses is not None
    first = responses[0].function_response
    second = responses[1].function_response
    assert first is not None and second is not None
    assert (first.id, first.name, first.response) == (
        "c1",
        "search_products",
        {"output": {"count": 0}},
    )
    assert second.response == {"error": {"error": "bad"}}


def test_generated_ids_are_not_sent_back_results_match_by_order_and_name() -> None:
    generated = f"{GENERATED_ID_PREFIX}abc"
    messages = [
        LlmMessage(
            role="assistant",
            tool_calls=[ToolCall(id=generated, name="show_results", arguments={})],
        ),
        LlmMessage(
            role="tool",
            tool_results=[ToolResult(call_id=generated, name="show_results", content={})],
        ),
    ]

    contents = to_gemini_contents(messages)

    call_part = contents[0].parts[0]  # type: ignore[index]
    result_part = contents[1].parts[0]  # type: ignore[index]
    assert call_part.function_call is not None and call_part.function_call.id is None
    assert result_part.function_response is not None
    assert result_part.function_response.id is None
    assert result_part.function_response.name == "show_results"


def test_assistant_text_and_calls_go_in_one_model_content() -> None:
    contents = to_gemini_contents(
        [
            LlmMessage(
                role="assistant",
                text="Let me look.",
                tool_calls=[
                    ToolCall(id="c1", name="search_products", arguments={"keywords": ["x"]})
                ],
            )
        ]
    )

    assert len(contents) == 1
    parts = contents[0].parts
    assert parts is not None and parts[0].text == "Let me look." and parts[1].function_call


# ---------- from_gemini_response ----------
def test_response_text_only() -> None:
    parsed = from_gemini_response(_response(types.Part(text="No flights, sorry.")))

    assert parsed.response == LlmResponse(text="No flights, sorry.")


def test_response_skips_thought_parts() -> None:
    parsed = from_gemini_response(
        _response(types.Part(text="thinking...", thought=True), types.Part(text="Answer."))
    )

    assert parsed.response.text == "Answer."


def test_response_function_calls_keep_ids_and_signatures() -> None:
    parsed = from_gemini_response(
        _response(
            types.Part(
                function_call=types.FunctionCall(
                    id="p1", name="search_products", args={"category": "laptops"}
                ),
                thought_signature=b"sig",
            ),
            types.Part(function_call=types.FunctionCall(id="p2", name="search_products")),
        )
    )

    assert parsed.response.text is None
    assert [(c.id, c.name, c.arguments) for c in parsed.response.tool_calls] == [
        ("p1", "search_products", {"category": "laptops"}),
        ("p2", "search_products", {}),
    ]
    assert parsed.signatures == {"p1": b"sig"}


def test_response_without_call_ids_gets_generated_unique_ids() -> None:
    parsed = from_gemini_response(
        _response(
            types.Part(
                function_call=types.FunctionCall(name="search_products", args={"keywords": ["a"]})
            ),
            types.Part(
                function_call=types.FunctionCall(name="search_products", args={"keywords": ["b"]})
            ),
        )
    )

    ids = [c.id for c in parsed.response.tool_calls]
    assert all(i.startswith(GENERATED_ID_PREFIX) for i in ids)
    assert len(set(ids)) == 2


def test_round_trip_through_contents_keeps_calls() -> None:
    original = _response(
        types.Part(
            function_call=types.FunctionCall(
                id="p1", name="show_results", args={"message": "m", "groups": []}
            ),
            thought_signature=b"s",
        )
    )
    parsed = from_gemini_response(original)
    message = LlmMessage(role="assistant", tool_calls=parsed.response.tool_calls)

    [content] = to_gemini_contents([message], parsed.signatures)

    assert content.role == "model"
    assert content.parts == original.candidates[0].content.parts


@pytest.mark.parametrize(
    "response",
    [
        types.GenerateContentResponse(candidates=[]),
        types.GenerateContentResponse(
            prompt_feedback=types.GenerateContentResponsePromptFeedback(
                block_reason=types.BlockedReason.SAFETY
            )
        ),
        types.GenerateContentResponse(
            candidates=[types.Candidate(finish_reason=types.FinishReason.SAFETY)]
        ),
        types.GenerateContentResponse(
            candidates=[types.Candidate(content=types.Content(role="model", parts=[]))]
        ),
        types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(role="model", parts=[types.Part(text="  ")]),
                    finish_reason=types.FinishReason.MAX_TOKENS,
                )
            ]
        ),
    ],
    ids=["no-candidates", "prompt-blocked", "candidate-blocked", "no-parts", "blank-text"],
)
def test_blocked_or_empty_responses_are_unavailable(
    response: types.GenerateContentResponse,
) -> None:
    with pytest.raises(LlmUnavailable):
        from_gemini_response(response)


# ---------- Error mapping ----------
def _api_error(cls: type[genai_errors.APIError], code: int, status: str) -> genai_errors.APIError:
    return cls(code, {"error": {"code": code, "status": status, "message": "x"}})


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_api_error(genai_errors.ClientError, 429, "RESOURCE_EXHAUSTED"), LlmRateLimited),
        (genai_errors.ClientError(0, {"error": {"status": "RESOURCE_EXHAUSTED"}}), LlmRateLimited),
        (_api_error(genai_errors.ServerError, 503, "UNAVAILABLE"), LlmUnavailable),
        (_api_error(genai_errors.ServerError, 500, "INTERNAL"), LlmUnavailable),
        (_api_error(genai_errors.ClientError, 400, "INVALID_ARGUMENT"), LlmUnavailable),
        (_api_error(genai_errors.ClientError, 403, "PERMISSION_DENIED"), LlmUnavailable),
        (httpx.ConnectError("down"), LlmUnavailable),
        (httpx.ReadTimeout("slow"), LlmUnavailable),
        (TimeoutError(), LlmUnavailable),
        (RuntimeError("anything"), LlmUnavailable),
    ],
)
def test_map_gemini_error(error: Exception, expected: type[Exception]) -> None:
    assert type(map_gemini_error(error)) is expected


# ---------- The client ----------
class StubModels:
    def __init__(self, result: Any = None, error: BaseException | None = None) -> None:
        self.result = result
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        if isinstance(self.result, float):
            await asyncio.sleep(self.result)
        return self.result


def _client(models: StubModels, **settings: Any) -> tuple[GeminiLlmClient, Any]:
    closed: list[bool] = []

    async def aclose() -> None:
        closed.append(True)

    stub = SimpleNamespace(aio=SimpleNamespace(models=models, aclose=aclose), closed=closed)
    config = Settings(_env_file=None, gemini_model="test-model", **settings)  # type: ignore[call-arg]
    return GeminiLlmClient(config, client=stub), stub  # type: ignore[arg-type]


SPECS = [ToolSpec(name="t", description="d", parameters={"type": "object", "properties": {}})]


async def test_generate_sends_model_system_tools_and_turns_off_afc() -> None:
    models = StubModels(result=_response(types.Part(text="Hello.")))
    client, _ = _client(models)

    result = await client.generate(
        system="SYSTEM", messages=[LlmMessage(role="user", text="hi")], tools=SPECS
    )

    assert result == LlmResponse(text="Hello.")
    [sent] = models.calls
    assert sent["model"] == "test-model"
    config: types.GenerateContentConfig = sent["config"]
    assert config.system_instruction == "SYSTEM"
    assert config.automatic_function_calling is not None
    assert config.automatic_function_calling.disable is True
    assert config.tools is not None
    assert config.tools[0].function_declarations is not None
    assert config.tools[0].function_declarations[0].name == "t"
    assert sent["contents"][0].parts[0].text == "hi"


# ---------- Thought signatures: kept per turn ----------
def _signed_call(call_id: str, signature: bytes) -> Any:
    return _response(
        types.Part(
            function_call=types.FunctionCall(id=call_id, name="search_products", args={}),
            thought_signature=signature,
        )
    )


def _after(calls: list[ToolCall]) -> list[LlmMessage]:
    """The turn's messages after the model made `calls` and got their results."""
    return [
        LlmMessage(role="user", text="laptops"),
        LlmMessage(role="assistant", tool_calls=calls),
        LlmMessage(
            role="tool",
            tool_results=[
                ToolResult(call_id=c.id, name=c.name, content={"search_id": "s1"}) for c in calls
            ],
        ),
    ]


def _sent_signatures(models: StubModels, call_index: int) -> list[bytes | None]:
    contents = models.calls[call_index]["contents"]
    return [
        part.thought_signature
        for content in contents
        for part in content.parts
        if part.function_call is not None
    ]


async def test_a_turn_sends_back_its_thought_signatures() -> None:
    models = StubModels(result=_signed_call("p1", b"sig"))
    client, _ = _client(models)
    turn = client.start_turn()
    first = await turn.generate(system="s", messages=[], tools=SPECS)

    models.result = _response(types.Part(text="done"))
    await turn.generate(system="s", messages=_after(first.tool_calls), tools=SPECS)

    assert _sent_signatures(models, 1) == [b"sig"]


async def test_direct_generate_calls_keep_no_signatures() -> None:
    models = StubModels(result=_signed_call("p1", b"sig"))
    client, _ = _client(models)
    first = await client.generate(system="s", messages=[], tools=SPECS)

    models.result = _response(types.Part(text="done"))
    await client.generate(system="s", messages=_after(first.tool_calls), tools=SPECS)

    assert _sent_signatures(models, 1) == [None]


async def test_a_new_turn_never_reuses_an_earlier_turns_signatures() -> None:
    models = StubModels(result=_signed_call("p1", b"old-turn"))
    client, _ = _client(models)
    old_turn = client.start_turn()
    old_calls = (await old_turn.generate(system="s", messages=[], tools=SPECS)).tool_calls

    models.result = _response(types.Part(text="done"))
    new_turn = client.start_turn()
    await new_turn.generate(system="s", messages=_after(old_calls), tools=SPECS)

    assert _sent_signatures(models, 1) == [None]
    assert new_turn.signatures == {}


async def test_two_chats_with_the_same_call_id_keep_their_own_signatures() -> None:
    """Interleaved turns of two chats; the provider reuses the call id "p1"."""
    models = StubModels()
    client, _ = _client(models)
    chat_a, chat_b = client.start_turn(), client.start_turn()

    models.result = _signed_call("p1", b"sig-a")
    calls_a = (await chat_a.generate(system="s", messages=[], tools=SPECS)).tool_calls
    models.result = _signed_call("p1", b"sig-b")
    calls_b = (await chat_b.generate(system="s", messages=[], tools=SPECS)).tool_calls

    models.result = _response(types.Part(text="done"))
    await chat_a.generate(system="s", messages=_after(calls_a), tools=SPECS)
    await chat_b.generate(system="s", messages=_after(calls_b), tools=SPECS)

    assert _sent_signatures(models, 2) == [b"sig-a"]
    assert _sent_signatures(models, 3) == [b"sig-b"]


async def test_a_turn_stores_one_entry_per_signed_call_and_nothing_else() -> None:
    models = StubModels(
        result=_response(
            types.Part(
                function_call=types.FunctionCall(id="p1", name="search_products", args={}),
                thought_signature=b"sig-1",
            ),
            types.Part(function_call=types.FunctionCall(id="p2", name="search_products")),
        )
    )
    client, _ = _client(models)
    turn = client.start_turn()
    first = await turn.generate(system="s", messages=[], tools=SPECS)
    models.result = _signed_call("p3", b"sig-3")
    await turn.generate(system="s", messages=_after(first.tool_calls), tools=SPECS)

    assert turn.signatures == {"p1": b"sig-1", "p3": b"sig-3"}


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_api_error(genai_errors.ClientError, 429, "RESOURCE_EXHAUSTED"), LlmRateLimited),
        (_api_error(genai_errors.ServerError, 503, "UNAVAILABLE"), LlmUnavailable),
        (httpx.ConnectError("down"), LlmUnavailable),
        (httpx.ReadTimeout("slow"), LlmUnavailable),
        (TimeoutError(), LlmUnavailable),
        (ValueError("odd sdk bug"), LlmUnavailable),
    ],
)
async def test_generate_maps_sdk_errors(error: Exception, expected: type[Exception]) -> None:
    client, _ = _client(StubModels(error=error))

    with pytest.raises(expected) as caught:
        await client.generate(system="s", messages=[], tools=[])

    assert type(caught.value) is expected
    assert caught.value.__cause__ is None


async def test_a_failed_call_logs_its_http_code_and_status(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A 5xx overload and a 429 quota error must be told apart in the log, not both "ServerError".
    client, _ = _client(StubModels(error=_api_error(genai_errors.ServerError, 503, "UNAVAILABLE")))

    with caplog.at_level(logging.WARNING), pytest.raises(LlmUnavailable):
        await client.generate(system="s", messages=[], tools=[])

    assert "ServerError 503 UNAVAILABLE" in caplog.text


async def test_generate_times_out_with_llm_timeout() -> None:
    client, _ = _client(StubModels(result=5.0), llm_timeout_seconds=0.05)

    with pytest.raises(LlmUnavailable):
        await client.generate(system="s", messages=[], tools=[])


async def test_generate_empty_response_is_unavailable() -> None:
    client, _ = _client(StubModels(result=types.GenerateContentResponse(candidates=[])))

    with pytest.raises(LlmUnavailable):
        await client.generate(system="s", messages=[], tools=[])


async def test_aclose_closes_the_sdk_client() -> None:
    client, stub = _client(StubModels())

    await client.aclose()

    assert stub.closed == [True]


def test_missing_key_is_a_clear_config_error() -> None:
    settings = Settings(_env_file=None, gemini_api_key=None)  # type: ignore[call-arg]

    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        GeminiLlmClient(settings)


async def test_real_sdk_client_builds_without_network_and_key_is_never_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = Settings(_env_file=None, gemini_api_key=FAKE_KEY)  # type: ignore[call-arg]
    client = GeminiLlmClient(settings)
    models = StubModels(error=RuntimeError("boom"))
    client._client.aio.models.generate_content = models.generate_content  # type: ignore[method-assign]

    with caplog.at_level(logging.DEBUG), pytest.raises(LlmUnavailable):
        await client.generate(system="s", messages=[], tools=[])
    await client.aclose()

    assert FAKE_KEY not in caplog.text
    assert FAKE_KEY not in repr(settings)
