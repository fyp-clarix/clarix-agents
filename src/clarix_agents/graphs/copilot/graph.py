"""The copilot graph (2026-12-01 design).

A supervisor reads the user's message and role and hands work to specialists (requests, donations, events,
allocation, organization, missions, admin, help). Each specialist asks for missing details, validates them,
and ends every change in a confirm card; nothing is written until the user confirms it.

Phase 1 is the skeleton: the supervisor node answers directly with Claude Haiku, so the whole path (backend →
agents → model → stream → stored reply) works end to end. Specialists and tools arrive in phase 2.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from ...config import settings

SYSTEM = (
    "You are the Clarix copilot, helping people coordinate disaster relief in Malaysia. "
    "Be brief and plain. You can explain how Clarix works and what the user can do next. "
    "You never claim to have changed anything: changes need the user's confirmation on a card, "
    "and that ability is not switched on yet."
)


class CopilotState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    platform_role: str


@dataclass
class TurnContext:
    """Who the copilot is acting for in this turn; tools receive it, never the model."""

    thread_id: str
    account_id: str
    platform_role: str
    delegated_token: str


def _model() -> Any:
    from langchain_anthropic import ChatAnthropic

    key = settings().anthropic_api_key
    return ChatAnthropic(model=settings().model, api_key=key.get_secret_value() if key else None, max_tokens=1024)


async def supervisor(state: CopilotState) -> dict[str, Any]:
    prompt = [SystemMessage(SYSTEM + f" The user's platform role is {state['platform_role']}."), *state["messages"]]
    reply = await _model().ainvoke(prompt)
    return {"messages": [reply]}


def build_graph() -> Any:
    graph = StateGraph(CopilotState)
    graph.add_node("supervisor", supervisor)
    graph.add_edge(START, "supervisor")
    graph.add_edge("supervisor", END)
    return graph.compile()


_graph = None


async def run_turn(history: list[dict[str, Any]], context: TurnContext) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Yields (event, data) pairs for the SSE stream: "progress" notes and "token" pieces as the turn runs, then one
    "final". The reply text streams token by token alongside the progress notes."""
    global _graph
    if settings().anthropic_api_key is None:
        text = "The copilot isn't connected to its language model yet (ANTHROPIC_API_KEY is not set)."
        yield "final", {"content": text, "parts": []}
        return
    _graph = _graph or build_graph()

    messages: list[BaseMessage] = [
        HumanMessage(m["content"]) if m["role"] == "USER" else AIMessage(m["content"])
        for m in history
        if m.get("content")
    ]
    # A short note on what the copilot is doing; specialists add their own (for example "Checking stock…").
    yield "progress", {"text": "Thinking…"}
    content = ""
    async for chunk, _meta in _graph.astream(
        {"messages": messages, "platform_role": context.platform_role}, stream_mode="messages"
    ):
        piece = (
            chunk.content
            if isinstance(chunk.content, str)
            else "".join(part.get("text", "") for part in chunk.content if isinstance(part, dict))
        )
        if piece:
            content += piece
            yield "token", {"text": piece}
    yield "final", {"content": content, "parts": []}
