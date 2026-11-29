from dataclasses import dataclass


class VoiceUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class VoiceResult:
    audio: bytes
    content_type: str
