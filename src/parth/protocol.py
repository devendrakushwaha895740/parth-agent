from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ProtocolMessage(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: str


class Hello(ProtocolMessage):
    type: Literal["hello"]
    tenant_id: str
    user: dict[str, Any]
    app_id: str
    locale: str = "en"
    token: str | None = None


class UserMessage(ProtocolMessage):
    type: Literal["user_message"]
    session_id: str
    text: str
    context: dict[str, Any] = Field(default_factory=dict)


class ToolResultMessage(ProtocolMessage):
    type: Literal["tool_result"]
    call_id: str
    result: Any = None
    is_error: bool = False


class ConfirmMessage(ProtocolMessage):
    type: Literal["confirm"]
    action_id: str
    approved: bool


class OpenRouterKeyMessage(ProtocolMessage):
    type: Literal["openrouter_key"]
    request_id: str
    api_key: str


class ResumeMessage(ProtocolMessage):
    type: Literal["resume"]
    session_id: str
    interrupted: bool = False


class CancelMessage(ProtocolMessage):
    type: Literal["cancel"]


ClientMessage = (
    Hello | UserMessage | ToolResultMessage | ConfirmMessage | OpenRouterKeyMessage
    | ResumeMessage | CancelMessage
)


def parse_client_message(payload: Any) -> ClientMessage:
    kind = payload.get("type") if isinstance(payload, dict) else None
    models = {
        "hello": Hello,
        "user_message": UserMessage,
        "tool_result": ToolResultMessage,
        "confirm": ConfirmMessage,
        "openrouter_key": OpenRouterKeyMessage,
        "resume": ResumeMessage,
        "cancel": CancelMessage,
    }
    if kind not in models:
        raise ValueError(f"Unknown client message type: {kind}")
    return models[kind].model_validate(payload)


def server_message(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": kind, **fields}
