# Parth Agent

Parth Agent is a standalone Python 3.11+ foundation for an app-agnostic agent that operates web portals through generic browser UI tools. The browser widget owns browser execution and voice UX; the Python service handles model routing, safety checks, sessions, and protocol transport.

## Architecture

- `parth.agent.loop` implements a thin perceive/think/act/verify loop, action limits, confirmations, interruption behavior, and language/style instructions.
- `parth.llm` defines normalized message/tool types and role-based model routing. OpenRouter is implemented; Anthropic and Gemini are explicit adapter stubs. The loop requests the `agent` role, not a provider.
- `parth.tools` provides generic UI JSON schemas and an eight-second browser request executor.
- `parth.tenants` loads tenant role, voice, and app manifest configuration. All stored sessions, playbooks, and audit entries are tenant-scoped.
- `parth.training` stores tenant users, job profiles, scoped playbooks/rules/knowledge/demo scripts, approvals, audit events, and access requests in SQLite.
- `parth.voice` contains provider interfaces and fakes only. Voice stays in the browser.
- `parth.main` exposes `GET /health` and `WS /ws`.

The agent treats page content as untrusted data, permits any HTTP(S) domain in unrestricted mode, requires confirmation for sensitive controls, blocks password/OTP/payment typing, and prevents duplicate sensitive actions within two minutes. An omitted or empty `allowed_domains` list disables manifest domain checks. Training retrieval requires a verified identity and returns only approved items matching the current user's tenant, job profiles, or personal scope. Personal items are private to their owner; job-profile and tenant items require a scope approver. Sessions use an in-memory TTL store.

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

With empty model settings, the service starts normally and replies `AI is not configured yet`. Configure `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL` in `.env` to use any OpenAI-compatible provider. If those values are empty, `OPENROUTER_API_KEY` and `OPENROUTER_MODEL` remain the defaults. Optional `LLM_MAX_TOKENS`, `LLM_TIMEOUT`, and `LLM_FALLBACKS` settings are documented in `.env.example`; fallback entries use `base_url|model|ENV_NAME_OF_KEY`. Never place secrets in source control or logs.

Check `http://127.0.0.1:8000/health` for `{"status":"ok"}`. Run tests with `pytest`.

## Scoped training and review

The demo tenant's approval policy is in `tenants.yaml`. Trusted JWT claims may include `job_profiles` as profile IDs; they seed memberships only when a tenant user is first registered. Later profile assignments are managed by tenant approvers, not by the user. Unverified widget identities cannot read scoped training or use playbooks.

Open `http://127.0.0.1:8000/widget/admin.html` for the training/review screen. Authenticate with a signed identity token. The matching `/admin` API supports job profiles, tenant users, training drafts, approvals, scope reassignment, rollback drafts, and access-request review. A rollback creates a new draft and must be approved before runtime use. The admin screen stores the token only in the current tab's `sessionStorage`.

Training content has a scope (`tenant`, `job_profile`, or `user`), owner/trainer, visibility, approval, and version metadata. Personal entries are private and immediately usable by their owner; other scopes remain drafts until an authorized approver approves them. Configure trainer and approver roles/profile IDs in the tenant configuration. The demo uses `tenant_admin` for tenant-wide approval and `hr-manager` for job-profile approvals. A hard rule wins over a soft rule with the same rule key; conflicting hard rules resolve to the strictest effect (`deny` > `require_confirmation` > `allow`).

When a user asks for an approved playbook owned by another job profile, Parth refuses to run it and records an access request. An approver can review the request; granting it adds the requested job profile to that user, so it should only be approved after verifying the user's role. The portal remains the final authority for page permissions.

Training creation requires confirmation that examples use dummy data. Email addresses, phone numbers, long numeric identifiers, and payload values under personal-data field names are masked before storage. For resume/candidate data, the default is deny: a tenant must explicitly set `allow_resume_text_to_llm: true` and provide its own API key through `TENANT_OPENROUTER_API_KEYS_JSON`, for example:

```dotenv
TENANT_OPENROUTER_API_KEYS_JSON='{"demo":"<tenant-owned-key>"}'
```

Keep that value local and secret. The local development `demo` tenant is the sole exception and may use the platform `LLM_API_KEY` (or legacy `OPENROUTER_API_KEY`) from `.env`; all other tenants remain denied by default and do not receive the platform key. Resume processing uses the configured OpenAI-compatible agent endpoint.

## Browser widget

The self-contained vanilla-JS widget is served from `/widget/`. Portal owners can add one script tag; no portal markup changes or element IDs are needed:

```html
<script src="http://localhost:8000/widget/parth.js"
        data-tenant="demo"
        data-app="demo-hrms"
        data-user-name=""
        data-user-role=""
        defer></script>
```

The widget derives a display name/role from common page labels when the `data-user-*` attributes are empty, and otherwise uses `unknown/unverified`. It discovers controls using temporary in-memory refs, not portal attributes, and isolates its UI in a Shadow DOM. An optional `window.ParthConfig` object can provide `serviceUrl`, `websocketUrl`, `tenant`, `app`, `locale`, or a signed `token`.

When `UNRESTRICTED_MODE=false`, set `ALLOWED_ORIGINS` in `.env` to a comma-separated list of exact portal origins, for example `ALLOWED_ORIGINS=http://localhost:5037,https://localhost:7177`. The same allowlist is used for CORS, WebSocket Origin validation, and browser-action origin checks. Add the origin that serves the portal page; the widget service origin need not be the portal origin. The demo manifest's domain list is likewise enforced only in restricted mode.

`UNRESTRICTED_MODE` defaults to `true` for local cross-portal testing. This allows any HTTP CORS/WebSocket origin and browser navigation origin, independent of manifest domains; `hello`/`hello_ack` and sensitive-action confirmations remain active. Set `UNRESTRICTED_MODE=false` to enable the `ALLOWED_ORIGINS` and manifest `allowed_domains` restrictions. When OpenRouter reports exhausted quota or credits, the widget asks for a replacement key in a password input and retries the pending task in memory. The key is not written to `.env`, browser storage, chat history, or logs. No HTTPS/SSL setup is included; use this recovery flow only on a trusted local connection.

Open `http://localhost:8000/widget/test/index.html` for a mixed-form demo and in-page snapshot/action self-check. Widget assets are static ES modules with no bundler or CDN dependencies.

## Protocol

Clients connect to `/ws`, send `hello`, and receive `hello_ack` with the allowed portal origins before sending `user_message`. The server emits `tool_request` events for the browser to execute and awaits matching `tool_result` messages. Sensitive actions pause on `confirm_request`; clients reply with `confirm`. `cancel` ends the current task. See [docs/protocol.md](docs/protocol.md) for message shapes and browser snapshot details.
