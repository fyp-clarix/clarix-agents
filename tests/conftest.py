import os

# Test settings before the app reads them. Blank values mean "not set" and override any developer .env, so no real
# backend, database, Redis or model is ever contacted from tests.
os.environ.update(
    {
        "AGENT_SERVICE_TOKEN": "t" * 40,
        "BACKEND_URL": "http://backend.test/api/v1",
        "ANTHROPIC_API_KEY": "",
        "GEMINI_API_KEY": "",
        "MODEL_PROVIDER": "",
        "AGENT_DATABASE_URL": "",
        "REDIS_URL": "",
    }
)
