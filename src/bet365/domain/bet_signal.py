from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from bet365.domain.partner_api import PartnerApiError, PartnerSystem

type BetResult = Literal["hit", "miss", "return"]
type BetStreamEventKind = Literal["bet_new", "bet_update"]


@dataclass(frozen=True)
class BetSignal:
    id: int
    sport: str
    league: str
    home: str
    away: str
    bet: str
    bet_name: str
    odds: float | None
    min_odds: float | None
    bet_link: str | None
    system: PartnerSystem
    result: BetResult | None
    created_at: datetime


@dataclass(frozen=True)
class StreamConnectedEvent:
    systems: tuple[PartnerSystem, ...]


@dataclass(frozen=True)
class StreamBetEvent:
    kind: BetStreamEventKind
    signal: BetSignal


@dataclass(frozen=True)
class StreamReconnectingEvent:
    reason: str
    delay_seconds: float


type PartnerStreamEvent = (
    StreamConnectedEvent | StreamBetEvent | StreamReconnectingEvent
)


class PartnerStreamFatalError(PartnerApiError):
    pass


class BetSignalStorageError(Exception):
    pass


class BetSignalRepository(Protocol):
    async def upsert(
        self,
        account_id: int,
        signal: BetSignal,
    ) -> datetime | None: ...

    async def mark_opened(
        self,
        account_id: int,
        signal_id: int,
        opened_at: datetime,
    ) -> None: ...
