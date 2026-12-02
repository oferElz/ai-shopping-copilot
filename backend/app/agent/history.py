"""Turn stored chat messages into provider-neutral `LlmMessage`s for one turn."""

from collections.abc import Sequence

from app.contracts.schemas import LlmMessage, MessageOut, ProductGroup, RequestLimits

TURN_SEPARATOR = "\n\n"


def money(value: float) -> str:
    """A limit: $300, $1,000, $299.99."""
    text = f"{value:,.2f}"
    return f"${text[:-3]}" if text.endswith(".00") else f"${text}"


def limits_text(limits: RequestLimits) -> str:
    """The declared limits of a request, e.g. "max $300", "max $300, min rating 4", or
    "no limits"."""
    parts: list[str] = []
    if limits.max_price is not None:
        parts.append(f"max {money(limits.max_price)}")
    if limits.min_rating is not None:
        parts.append(f"min rating {limits.min_rating:g}")
    return ", ".join(parts) or "no limits"


def shown_line(group: ProductGroup) -> str:
    """A compact note of what a past reply showed, so follow-ups work. The prices were on the
    shown cards, so the model may compare against them. The request's declared limits are in
    parentheses, so a refinement can declare them again; snapshots saved before declared
    requests have none. Related groups (other options outside the request) are marked "related"."""
    prefix = "related" if group.kind == "related" else "shown"
    label = group.label
    if group.request_limits is not None:
        label = f"{label} ({limits_text(group.request_limits)})"
    if not group.products:
        return f"[{prefix}: {label} → no matches]"
    items = ", ".join(f"{p.id} (${p.price:,.2f})" for p in group.products)
    return f"[{prefix}: {label} → {items}]"


def history_to_llm_messages(history: Sequence[MessageOut]) -> list[LlmMessage]:
    """User messages keep their text. Assistant messages get their text plus one
    `[shown: ...]` line per product group. Messages with nothing to say are skipped."""
    messages: list[LlmMessage] = []
    for message in history:
        if message.role == "user":
            if message.content.strip():
                messages.append(LlmMessage(role="user", text=message.content))
            continue
        lines = [message.content] if message.content.strip() else []
        lines.extend(shown_line(group) for group in message.groups)
        if lines:
            messages.append(LlmMessage(role="assistant", text="\n".join(lines)))
    return messages


def normalize_turns(messages: Sequence[LlmMessage]) -> list[LlmMessage]:
    """G1, the rules Gemini sets for multi-turn input:
    - the conversation starts with a user turn: leading assistant turns are dropped (the
      bounded history can start in the middle of an exchange);
    - back-to-back text turns of the same role are merged into one. Two user turns meet
      when a reply failed (only completed messages are history), and then the current user
      message follows the unanswered one.
    Turns with tool calls or tool results are never merged."""
    first_user = next((i for i, m in enumerate(messages) if m.role == "user"), len(messages))
    normalized: list[LlmMessage] = []
    for message in messages[first_user:]:
        previous = normalized[-1] if normalized else None
        if previous is not None and _mergeable(previous, message):
            normalized[-1] = LlmMessage(
                role=message.role,
                text=f"{previous.text}{TURN_SEPARATOR}{message.text}",
            )
        else:
            normalized.append(message)
    return normalized


def conversation_for_turn(history: Sequence[MessageOut], user_text: str) -> list[LlmMessage]:
    """The messages for the first model call of a turn: history, then the user's message."""
    messages = history_to_llm_messages(history)
    messages.append(LlmMessage(role="user", text=user_text))
    return normalize_turns(messages)


def _mergeable(previous: LlmMessage, message: LlmMessage) -> bool:
    return (
        previous.role == message.role
        and message.role in ("user", "assistant")
        and _is_text_only(previous)
        and _is_text_only(message)
    )


def _is_text_only(message: LlmMessage) -> bool:
    return not message.tool_calls and not message.tool_results and message.text is not None
