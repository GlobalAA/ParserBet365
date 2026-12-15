from dataclasses import dataclass


@dataclass(frozen=True)
class PartnerSystem:
    id: int
    name: str


@dataclass(frozen=True)
class PartnerSettings:
    is_active: bool
    domain: str
    websocket_enabled: bool
    max_requests_per_second: int | None
    systems: tuple[PartnerSystem, ...]


class PartnerApiError(Exception):
    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
