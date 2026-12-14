"""Calls to the backend API: the only way the agents change anything.

Two identities:
- ``as_service()`` for background agents writing their outputs to /internal/agent routes.
- ``as_user(token)`` for the copilot, with the delegated token the backend minted for this turn. It reads
  freely and writes only an action the user confirmed (sent with ``X-Copilot-Action``).
"""

from typing import Any

import httpx

from .config import settings


class BackendError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message


class Backend:
    def __init__(self, authorization: str):
        self._client = httpx.AsyncClient(
            base_url=settings().backend_url,
            headers={"authorization": authorization, "accept": "application/json"},
            timeout=httpx.Timeout(60.0),
        )

    async def get(self, path: str, **params: Any) -> Any:
        return await self._send("GET", path, params=params or None)

    async def get_bytes(self, path: str) -> tuple[bytes, str]:
        """A binary response (a proof photo for the evidence review) and its content type."""
        response = await self._client.get(path, headers={"accept": "image/*"})
        if response.status_code >= 400:
            raise BackendError(response.status_code, response.text[:200])
        return response.content, response.headers.get("content-type", "application/octet-stream")

    async def post(self, path: str, body: dict[str, Any] | None = None, *, action_id: str | None = None) -> Any:
        return await self._send("POST", path, json=body or {}, action_id=action_id)

    async def send(
        self, method: str, path: str, body: dict[str, Any] | None = None, *, action_id: str | None = None
    ) -> Any:
        return await self._send(method, path, json=body, action_id=action_id)

    async def _send(self, method: str, path: str, *, action_id: str | None = None, **kwargs: Any) -> Any:
        headers = {"x-copilot-action": action_id} if action_id else None
        response = await self._client.request(method, path, headers=headers, **kwargs)
        if response.status_code >= 400:
            try:
                message = response.json().get("message", response.text)
            except ValueError:
                message = response.text
            raise BackendError(response.status_code, message if isinstance(message, str) else str(message))
        return response.json() if response.content else None

    async def aclose(self) -> None:
        await self._client.aclose()


def as_service() -> Backend:
    return Backend(f"Service {settings().agent_service_token.get_secret_value()}")


def as_user(delegated_token: str) -> Backend:
    return Backend(f"Delegated {delegated_token}")
