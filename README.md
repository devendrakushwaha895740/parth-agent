# Parth Agent

Parth Agent is a standalone Python 3.11+ foundation for an app-agnostic agent that operates web portals through generic browser UI tools. The browser widget owns browser execution and voice UX; the Python service handles model routing, safety checks, sessions, and protocol transport.

## Architecture

- `parth.agent.loop` implements a thin perceive/think/act/verify loop, action limits, confirmations, interruption behavior, and language/style instructions.
- `parth.llm` defines normalized message/tool types and role-based model routing. OpenRouter is implemented; Anthropic and Gemini are explicit adapter stubs. The loop requests the `agent` role, not a provider.
- `parth.tools` provides generic UI JSON schemas and an eight-second browser request executor.
- `parth.tenants` loads tenant role, voice, and app manifest configuration. All stored sessions, playbooks, and audit entries are tenant-scoped.
- `parth.playbooks` defines validated playbooks and a SQLite CRUD store. Execution is intentionally a stub.
- `parth.voice` contains provider interfaces and fakes only. Voice stays in the browser.
- `parth.main` exposes `GET /health` and `WS /ws`.

The agent treats page content as untrusted data, restricts navigation to manifest domains, requires confirmation for sensitive controls, blocks password/OTP/payment typing, and prevents duplicate sensitive actions within two minutes. SQLite stores playbooks and audit data; sessions use an in-memory TTL store.

## Setup and run

From the `parth-agent` directory:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
Copy-Item .env.example .env
uvicorn parth.main:app --app-dir src --host 127.0.0.1 --port 8000
```

With empty model settings, the service starts normally and replies `AI is not configured yet`. Configure `OPENROUTER_API_KEY` and `OPENROUTER_MODEL` in `.env` to enable the OpenRouter adapter. Never place secrets in source control or logs.

Check `http://127.0.0.1:8000/health` for `{"status":"ok"}`. Run tests with `pytest`.

## Protocol

Clients connect to `/ws`, send `hello`, then `user_message`. The server emits `tool_request` events for the browser to execute and awaits matching `tool_result` messages. Sensitive actions pause on `confirm_request`; clients reply with `confirm`. `cancel` ends the current task. See [docs/protocol.md](docs/protocol.md) for message shapes and browser snapshot details.
