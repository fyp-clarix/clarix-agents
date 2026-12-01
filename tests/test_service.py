import asyncio

from fastapi.testclient import TestClient

from clarix_agents.api import turns
from clarix_agents.main import app
from clarix_agents.orchestrator import dispatcher as orchestration

SERVICE = {"authorization": "Service " + "t" * 40}
TURN = {
    "threadId": "019a0000-0000-7000-8000-000000000001",
    "accountId": "019a0000-0000-7000-8000-000000000002",
    "platformRole": "MEMBER",
    "message": "Hello",
    "delegatedToken": "delegated",
}


class FakeBackend:
    async def get(self, path: str, **_params):
        assert path == f"/copilot/threads/{TURN['threadId']}/messages"
        return {"items": [{"role": "USER", "content": "Hello"}]}

    async def aclose(self) -> None:
        pass


def test_health() -> None:
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}


def test_turns_refuse_anyone_but_the_backend() -> None:
    with TestClient(app) as client:
        assert client.post("/v1/turns", json=TURN).status_code == 401
        assert client.post("/v1/turns", json=TURN, headers={"authorization": "Service wrong"}).status_code == 401


def test_a_turn_streams_a_final_reply(monkeypatch) -> None:
    monkeypatch.setattr(turns, "as_user", lambda _token: FakeBackend())
    with TestClient(app) as client:
        response = client.post("/v1/turns", json=TURN, headers=SERVICE)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    # Without a model key the copilot says so instead of failing.
    assert "event: final" in response.text and "GEMINI_API_KEY" in response.text
    # A progress note comes before the reply.
    assert response.text.index("event: progress") < response.text.index("event: final")


async def test_the_orchestrator_merges_bursts_and_runs_triage_first(monkeypatch) -> None:
    monkeypatch.setattr(orchestration, "DEBOUNCE_SECONDS", 0.05)
    ran: list[tuple[str, str]] = []

    async def record(job: orchestration.Job) -> None:
        ran.append((job.agent, job.subject_id))

    d = orchestration.Dispatcher()
    d.register("allocation", record, resources=["request"], priority=1)
    d.register("triage", record, resources=["request"], priority=0)
    for _ in range(5):  # a burst of updates to one request
        d.on_message({"resource": "request", "id": "r1", "topics": []})
    d.on_message({"resource": "wallet", "id": "w1", "topics": []})  # nobody listens to wallets

    await asyncio.sleep(1.3)
    assert ran == [("triage", "r1"), ("allocation", "r1")]


def test_the_provider_is_gemini_first_then_claude_unless_chosen() -> None:
    from clarix_agents.config import Settings

    base = {"agent_service_token": "t" * 40, "_env_file": None}
    assert Settings(**base, gemini_api_key="g", anthropic_api_key="a").provider == "gemini"
    assert Settings(**base, anthropic_api_key="a").provider == "anthropic"
    assert (
        Settings(**base, model_provider="anthropic", gemini_api_key="g", anthropic_api_key="a").provider == "anthropic"
    )
    # Chosen but without its key: none, rather than silently using the other one.
    assert Settings(**base, model_provider="anthropic", gemini_api_key="g").provider is None
    assert Settings(**base).provider is None


def test_every_tool_schema_is_self_contained_and_lists_its_required_fields() -> None:
    """Gemini rejects $ref, and a required field that isn't among the properties."""
    import json

    from clarix_agents.graphs.copilot.specialists import _ALL
    from clarix_agents.tools.base import schema

    def check(node: dict) -> None:
        for name in node.get("required", []):
            assert name in node.get("properties", {}), name
        for prop in node.get("properties", {}).values():
            check(prop)
        if isinstance(node.get("items"), dict):
            check(node["items"])

    for tool in _ALL.values():
        params = schema(tool)["function"]["parameters"]
        assert "$ref" not in json.dumps(params) and "$defs" not in json.dumps(params), tool.name
        check(params)
