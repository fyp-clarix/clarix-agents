# clarix-agents

The Clarix multi-agent service (Python, FastAPI, LangGraph, Claude Haiku 5.5): the copilot, and the background
agents (triage, allocation, missions, briefings). Before project work, read the workspace `PROJECT_CONTEXT.md` and
the design in `docs/decisions.md` (2026-12-01 multi-agent row) and `docs/architecture.md` (agent contract).

## Rules that are not negotiable

- **Reads go to the `agent` views only** (`AGENT_DATABASE_URL`, a role in `clarix_agent_reader`). Never connect as
  the backend's database user, never read a table outside the `agent` schema, never write SQL.
- **Every change goes through the backend API.** Background agents use `as_service()` on `/internal/agent` routes
  only; the copilot uses `as_user(delegated_token)` and may change aid data only with a confirmed action
  (`X-Copilot-Action`). The backend enforces both; don't try to work around a 403.
- **Deterministic decisions.** Urgency scores, matches, shortages and flags come from pure functions in `rules/`
  with a version string, a breakdown and the same output for the same input. The model explains, asks for missing
  details and picks tools; it never decides a score or an allocation.
- **Every write is a confirm card.** A specialist validates the arguments, creates a `PendingAction` through
  `POST /copilot/threads/{id}/actions` (summary built from the validated arguments, not model prose), and waits
  for the user's answer. Money moves only as a donation. Top-ups, withdrawals and payouts are never offered.
- **No secrets or personal data in prompts or logs** beyond what the task needs (ids and display names).

## Layout

- `src/clarix_agents/main.py`: the app; `api/turns.py`: `POST /v1/turns` (called by the backend only).
- `graphs/copilot/`: the supervisor and specialists; `graphs/background/`: triage, allocation, missions, briefing.
- `orchestrator/`: the Redis `clarix:live` listener, debounce, ordering and sweep (code, not an LLM).
- `rules/`: urgency, matching, duplicates, suspicious appeals (pure functions); `tools/`: typed API calls.
- `data/db.py`: read-only view access; `backend.py`: the API client.

## Commands

- `uv sync`: install. `uv run pytest`: tests. `uv run ruff check src tests` and `uv run ruff format src tests`.
- `uv run python -c "from clarix_agents.main import run; run()"`: start on `PORT` (default 8000).

Copy `.env.example` to `.env`. `AGENT_SERVICE_TOKEN` must equal the backend's.
