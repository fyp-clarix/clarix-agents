"""The copilot's tools (2026-12-01).

Two kinds:
- **Read tools** call the API as the user and return a trimmed result to the model.
- **Write tools** never change anything themselves. They check the arguments, resolve ids to names, and prepare a
  ``PendingAction`` through the backend; the user sees it as a confirm card. Only after the user confirms does the
  copilot make that exact call (see ``execute_action``).

Every tool says which users may have it, so the model is only ever offered what the signed-in user could do.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from ..backend import Backend, BackendError

# Keys never shown to the model: contact details, wallet data, picture links, receipts.
_DROPPED = {"email", "phone", "walletAddress", "receipts", "chainTxHash", "publicAddress", "latitude", "longitude"}
_MAX_ITEMS = 25


def compact(value: Any) -> Any:
    """What the model sees of an API result: no personal or wallet data, no picture links, short lists."""
    if isinstance(value, dict):
        return {k: compact(v) for k, v in value.items() if k not in _DROPPED and not k.endswith(("Url", "Key"))}
    if isinstance(value, list):
        trimmed = [compact(v) for v in value[:_MAX_ITEMS]]
        if len(value) > _MAX_ITEMS:
            trimmed.append(f"… and {len(value) - _MAX_ITEMS} more")
        return trimmed
    return value


@dataclass
class Me:
    """The signed-in user, from GET /auth/me (contact details dropped)."""

    account_id: str
    display_name: str
    platform_role: str
    org_id: str | None = None
    org_name: str | None = None
    org_role: str | None = None
    volunteer: bool = False

    @property
    def is_admin(self) -> bool:
        return self.platform_role == "SYSTEM_ADMIN"

    def has(self, *roles: str) -> bool:
        # An ORG_ADMIN may do whatever any role of its organization may (2026-12-14), as in the backend.
        return self.org_role == "ORG_ADMIN" or self.org_role in roles

    def describe(self) -> str:
        if self.is_admin:
            return f"{self.display_name}, the system administrator"
        if self.org_role:
            volunteer = ", also a volunteer" if self.volunteer else ""
            return f"{self.display_name}, {self.org_role} of {self.org_name} (organization id {self.org_id}){volunteer}"
        return f"{self.display_name}, a member with no organization"

    @staticmethod
    def from_api(data: dict[str, Any]) -> "Me":
        m = data.get("membership") or {}
        return Me(
            account_id=data["id"],
            display_name=data["displayName"],
            platform_role=data["platformRole"],
            org_id=m.get("organizationId"),
            org_name=m.get("organizationName"),
            org_role=m.get("role"),
            volunteer=bool(m.get("volunteerEnabled")),
        )


@dataclass
class Ctx:
    """What a tool runs with. The model never sees the token or the backend."""

    backend: Backend
    me: Me
    thread_id: str
    #: The page the user is on (see graphs/copilot/graph.describe_page); a hint for the model, never an authority.
    page: dict[str, Any] | None = None
    _cache: dict[str, Any] = field(default_factory=dict)
    #: Cards a read tool adds to the reply (for example suggestion cards); streamed and stored with it.
    parts: list[dict[str, Any]] = field(default_factory=list)

    async def cached(self, path: str) -> Any:
        if path not in self._cache:
            self._cache[path] = await self.backend.get(path)
        return self._cache[path]


class ToolInputError(Exception):
    """A problem the user can fix (a missing or wrong detail); the model asks them about it."""


@dataclass
class Prepared:
    """A write ready for the user's confirmation."""

    method: str
    path: str
    body: dict[str, Any] | None
    title: str
    fields: list[tuple[str, str]]
    warning: str | None = None
    progress: str = "Working on it…"
    #: Images the user attached in chat, uploaded under this form field; the backend makes that upload itself.
    attachment_ids: list[str] = field(default_factory=list)
    upload_field: str | None = None


Allowed = Callable[[Me], bool]
everyone: Allowed = lambda me: not me.is_admin  # noqa: E731 - members of the public app (the admin can't request or donate)
anyone: Allowed = lambda me: True  # noqa: E731


@dataclass
class ReadTool:
    name: str
    description: str
    args: type[BaseModel]
    run: Callable[[Ctx, Any], Awaitable[Any]]
    allowed: Allowed = anyone
    progress: str = "Looking that up…"
    kind: str = "read"


@dataclass
class WriteTool:
    name: str
    description: str
    args: type[BaseModel]
    prepare: Callable[[Ctx, Any], Awaitable[Prepared]]
    allowed: Allowed = anyone
    kind: str = "write"


Tool = ReadTool | WriteTool


def schema(tool: Tool) -> dict[str, Any]:
    """The tool in the common function format, which both Gemini and Claude accept through LangChain.

    Nested models are inlined: Gemini's function calling does not accept JSON-schema ``$ref``/``$defs``.
    """
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": _inline(tool.args.model_json_schema()),
        },
    }


def _inline(schema_: dict[str, Any]) -> dict[str, Any]:
    defs = schema_.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(dict(defs[node["$ref"].rsplit("/", 1)[1]]))
            out = {}
            for k, v in node.items():
                if k == "properties":
                    # Field names: keep every one, a field may well be called "title".
                    out[k] = {name: walk(prop) for name, prop in v.items()}
                elif k != "title":  # pydantic's display label for a schema, not a field
                    out[k] = walk(v)
            return out
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema_)


async def run_read(tool: ReadTool, ctx: Ctx, raw: dict[str, Any]) -> str:
    try:
        result = await tool.run(ctx, tool.args.model_validate(raw))
        return json.dumps(compact(result), ensure_ascii=False, default=str)
    except ToolInputError as error:
        return f"Problem: {error}"
    except BackendError as error:
        return f"The API refused: {error.message}"
    except ValueError as error:
        return f"Invalid input: {error}"


async def prepare_card(tool: WriteTool, ctx: Ctx, raw: dict[str, Any]) -> dict[str, Any] | str:
    """The created PendingAction, or a problem for the model to take back to the user."""
    try:
        args = tool.args.model_validate(raw)
        prepared = await tool.prepare(ctx, args)
    except ToolInputError as error:
        return f"Problem: {error}"
    except BackendError as error:
        return f"The API refused: {error.message}"
    except ValueError as error:
        return f"Invalid input: {error}"
    summary: dict[str, Any] = {
        "title": prepared.title,
        "fields": [{"label": k, "value": v} for k, v in prepared.fields],
    }
    if prepared.warning:
        summary["warning"] = prepared.warning
    action = await ctx.backend.post(
        f"/copilot/threads/{ctx.thread_id}/actions",
        {
            "tool": tool.name,
            "method": prepared.method,
            "path": prepared.path,
            "body": prepared.body,
            "multipart": bool(prepared.attachment_ids),
            "summary": summary,
            **(
                {"attachmentIds": prepared.attachment_ids, "uploadField": prepared.upload_field}
                if prepared.attachment_ids
                else {}
            ),
        },
    )
    action["progress"] = prepared.progress
    return action


async def run_confirmed(
    backend: Backend, action_id: str, method: str, path: str, body: dict[str, Any] | None
) -> tuple[bool, Any]:
    """Makes one confirmed call exactly as given (the backend bound it to the action) and records the outcome.

    Returns (True, the API's answer) or (False, why it was refused). Shared by chat cards and accepted nudges.
    """
    try:
        result = await backend.send(method, path, body, action_id=action_id)
    except BackendError as error:
        await _record(backend, action_id, "FAILED")
        return False, error.message
    await _record(backend, action_id, "EXECUTED")
    return True, result


async def execute_action(ctx: Ctx, action_id: str) -> tuple[bool, str]:
    """Makes the confirmed call exactly as the card showed it; records the outcome. Returns (ok, detail)."""
    action = await ctx.backend.get(f"/copilot/actions/{action_id}")
    if action.get("attachmentIds"):
        # The backend uploads the stored images itself; the copilot never handles their bytes.
        try:
            result = await ctx.backend.post(f"/copilot/actions/{action_id}/execute")
        except BackendError as error:
            await _record(ctx.backend, action_id, "FAILED")
            return False, error.message
        await _record(ctx.backend, action_id, "EXECUTED")
    else:
        ok, result = await run_confirmed(ctx.backend, action_id, action["method"], action["path"], action.get("body"))
        if not ok:
            return False, result
    return True, json.dumps(compact(result), ensure_ascii=False, default=str) if result else "done"


async def _record(backend: Backend, action_id: str, status: str) -> None:
    try:
        await backend.post(f"/copilot/actions/{action_id}/result", {"status": status})
    except BackendError:
        pass  # the outcome is still in the API's own records
