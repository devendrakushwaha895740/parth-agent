# WebSocket protocol

Connect to `/ws`, then send a `hello` before any other message:

```json
{"type":"hello","tenant_id":"demo","user":{"name":"A User","role":"employee"},"app_id":"demo-hrms","locale":"en"}
```

An optional signed HS256 JWT may be supplied in `token`. Its `tenant_id` claim selects the tenant; `sub`, `name`, and `role` identify the user. A trusted `job_profiles` string-array claim can seed profile memberships on first registration. Tokens require `IDENTITY_JWT_SECRET`. Without a token, the configured tenant and supplied user are accepted as unverified unless `REQUIRE_VERIFIED_IDENTITY=true`; unverified users cannot retrieve scoped training or run playbooks.

## Client messages

- `hello`: `tenant_id`, `user`, `app_id`, `locale`; optional `token`.
- `user_message`: `session_id`, `text`, optional `context` containing current `url` and `title`.
- `tool_result`: `call_id`, `result`, optional `is_error`. Return results for browser-executed tools.
- `confirm`: `action_id`, `approved`. Respond to a consequential action confirmation.
- `openrouter_key`: `request_id`, `api_key`. Supply a replacement key only in response to `openrouter_key_request`; the widget does not store it.
- `resume`: `session_id`, `interrupted`. If interrupted is true, the agent asks whether the user completed the pending action manually and does not replay it.
- `cancel`: cancels the active task.

## Server messages

- `assistant_text`: `text`, `final`.
- `step_log`: `text`.
- `tool_request`: `call_id`, `name`, `args`. The browser executes the generic UI tool and returns `tool_result`. Browser results should avoid returning full page content when a compact result is sufficient.
- `confirm_request`: `action_id`, `summary`.
- `state`: `thinking`, `acting`, or `idle`.
- `notice`: `text`.
- `openrouter_key_request`: `request_id`, `prompt`. The widget collects the key in a password field without adding it to chat history.
- `error`: `code`, `message`.

The browser should implement `read_page` as a compact snapshot with `url`, `title`, and interactive `elements` (or `interactive_elements`). Each element has a temporary `ref`, `role`, `label`, `value`, and `state`; `type` and `aria_label` may also be provided to enforce safety. Supported tool names are `read_page`, `click`, `type`, `select`, `press_key`, `scroll`, `navigate`, `wait_for`, `ask_user`, and `run_playbook`.

Browser tool requests time out after eight seconds. After an action the agent requests a fresh `read_page` snapshot before continuing. A single `cancel` cancels the active task. For `run_playbook`, the server returns the approved scoped playbook steps to the agent; the agent executes them with the same guarded UI tools and verifies each action.

On successful `hello`, the server sends `hello_ack` with `tenant_id`, `verified`, and `allowed_origins`. The widget must only execute tools while the current portal `location.origin` is in this list. The service validates the WebSocket `Origin` against the same comma-separated `ALLOWED_ORIGINS` setting used by HTTP CORS, unless `UNRESTRICTED_MODE=true`, in which case `allowed_origins` is `["*"]`. The unrestricted mode is intended for local testing.
