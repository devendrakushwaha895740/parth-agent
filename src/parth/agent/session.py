import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentSession:
    session_id: str
    tenant_id: str
    user_id: str
    app_id: str
    locale: str = "en"
    verified: bool = False
    created_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    pending_action_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class SessionStore(ABC):
    @abstractmethod
    def put(self, session: AgentSession) -> None:
        raise NotImplementedError

    @abstractmethod
    def get(self, tenant_id: str, session_id: str) -> AgentSession | None:
        raise NotImplementedError


class InMemoryTTLSessionStore(SessionStore):
    def __init__(self, ttl_seconds: int = 3600):
        self.ttl_seconds = ttl_seconds
        self._sessions: dict[tuple[str, str], AgentSession] = {}

    def put(self, session: AgentSession) -> None:
        session.last_seen = time.time()
        self._sessions[(session.tenant_id, session.session_id)] = session

    def get(self, tenant_id: str, session_id: str) -> AgentSession | None:
        key = (tenant_id, session_id)
        session = self._sessions.get(key)
        if session is None:
            return None
        if time.time() - session.last_seen > self.ttl_seconds:
            del self._sessions[key]
            return None
        session.last_seen = time.time()
        return session
