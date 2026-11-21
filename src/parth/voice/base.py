from abc import ABC, abstractmethod


class SttProvider(ABC):
    @abstractmethod
    async def transcribe(self, audio: bytes, language: str | None = None) -> str:
        raise NotImplementedError


class TtsProvider(ABC):
    @abstractmethod
    async def synthesize(self, text: str, language: str | None = None) -> bytes:
        raise NotImplementedError


class RealtimeVoiceProvider(ABC):
    @abstractmethod
    async def connect(self, *args, **kwargs):
        raise NotImplementedError


class FakeSttProvider(SttProvider):
    async def transcribe(self, audio: bytes, language: str | None = None) -> str:
        return ""


class FakeTtsProvider(TtsProvider):
    async def synthesize(self, text: str, language: str | None = None) -> bytes:
        return b""


class FakeRealtimeVoiceProvider(RealtimeVoiceProvider):
    async def connect(self, *args, **kwargs):
        return None
