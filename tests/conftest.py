import os

# Test settings before the app reads them; no real backend, database, Redis or model is contacted.
os.environ.update(
    {
        "AGENT_SERVICE_TOKEN": "t" * 40,
        "BACKEND_URL": "http://backend.test/api/v1",
        "ANTHROPIC_API_KEY": "",
        "AGENT_DATABASE_URL": "",
        "REDIS_URL": "",
    }
)
for key in ("ANTHROPIC_API_KEY", "AGENT_DATABASE_URL", "REDIS_URL"):
    os.environ.pop(key)
