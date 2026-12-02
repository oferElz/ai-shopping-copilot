"""Small builders for scripted LLM responses."""

from typing import Any

from app.contracts.schemas import LlmResponse, ToolCall

_counter = 0

# (label, search_id) shows the whole search; (label, search_id, ids) shows a subset.
Group = tuple[str, str] | tuple[str, str, list[int]]


def call(name: str, call_id: str | None = None, **arguments: Any) -> ToolCall:
    global _counter
    _counter += 1
    return ToolCall(id=call_id or f"call-{_counter}", name=name, arguments=arguments)


def search(call_id: str | None = None, **arguments: Any) -> LlmResponse:
    return LlmResponse(tool_calls=[call("search_products", call_id, **arguments)])


def group(spec: Group) -> dict[str, Any]:
    if len(spec) == 2:
        label, search_id = spec
        return {"label": label, "search_id": search_id}
    label, search_id, ids = spec
    return {"label": label, "search_id": search_id, "product_ids": ids}


def show_call(message: str, *groups: Group) -> ToolCall:
    return call("show_results", message=message, groups=[group(g) for g in groups])


def show(message: str, *groups: Group) -> LlmResponse:
    return LlmResponse(tool_calls=[show_call(message, *groups)])


def text(value: str) -> LlmResponse:
    return LlmResponse(text=value)


# ---------- declared requests ----------
DEFAULT_REQUEST_ID = "r1"


def declare_call(*requests: dict[str, Any], call_id: str | None = None) -> ToolCall:
    """A `declare_requests` call; default: one request "r1" without limits."""
    declared = list(requests) or [{"id": DEFAULT_REQUEST_ID, "label": "request"}]
    return call("declare_requests", call_id, requests=declared)


def declare(*requests: dict[str, Any]) -> LlmResponse:
    return LlmResponse(tool_calls=[declare_call(*requests)])


def with_declaration(responses: list[LlmResponse]) -> list[LlmResponse]:
    """For scripts that test something other than declaring: in each turn, the first
    response that calls `search_products` also declares one request "r1" without limits, and
    every `search_products` call without a `request_id` serves "r1". The declaration goes
    LAST in that response, so the search results keep their positions (the server runs it
    first anyway). A text-only response or a `show_results` call ends a turn. Scripts that
    already declare are left alone."""
    if any(c.name == "declare_requests" for r in responses for c in r.tool_calls):
        return responses
    out: list[LlmResponse] = []
    declared = False
    for response in responses:
        calls = [
            c.model_copy(update={"arguments": {"request_id": DEFAULT_REQUEST_ID, **c.arguments}})
            if c.name == "search_products"
            else c
            for c in response.tool_calls
        ]
        if not declared and any(c.name == "search_products" for c in calls):
            calls.append(declare_call())
            declared = True
        if not calls or any(c.name == "show_results" for c in calls):
            declared = False
        out.append(response.model_copy(update={"tool_calls": calls}))
    return out
