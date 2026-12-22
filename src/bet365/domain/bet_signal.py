from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal, Protocol

from bet365.domain.partner_api import PartnerApiError, PartnerSystem

DEFAULT_MAX_SIGNAL_AGE_SECONDS = 300

type BetResult = Literal["hit", "miss", "return"]
type BetStreamEventKind = Literal["bet_new", "bet_update"]


class BetPlacementStatus(StrEnum):
    PLACED = "placed"
    SELECTION_NOT_FOUND = "selection_not_found"
    SELECTION_BLOCKED = "selection_blocked"
    STAKE_INPUT_NOT_FOUND = "stake_input_not_found"
    PLACE_BET_BUTTON_NOT_FOUND = "place_bet_button_not_found"
    SLIP_TIMEOUT = "slip_timeout"
    SLIP_BUSY = "slip_busy"
    EXPIRED = "expired"


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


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

    def age_seconds(self, now: datetime) -> float:
        return (_ensure_utc(now) - _ensure_utc(self.created_at)).total_seconds()

    def is_expired(
        self,
        now: datetime,
        max_age_seconds: int = DEFAULT_MAX_SIGNAL_AGE_SECONDS,
    ) -> bool:
        return self.age_seconds(now) > max_age_seconds


@dataclass(frozen=True)
class StoredBetSignalState:
    opened_at: datetime | None
    placement_status: BetPlacementStatus | None

    @property
    def is_handled(self) -> bool:
        return self.opened_at is not None or self.placement_status is not None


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
    ) -> StoredBetSignalState: ...

    async def mark_opened(
        self,
        account_id: int,
        signal_id: int,
        opened_at: datetime,
    ) -> None: ...

    async def record_placement(
        self,
        account_id: int,
        signal_id: int,
        status: BetPlacementStatus,
        *,
        placed_at: datetime | None = None,
    ) -> None: ...
