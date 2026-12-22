import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime
from typing import Self

from bet365.application.bet_slip import (
    BET_SLIP_CLEAR_TIMEOUT_SECONDS,
    is_bet_slip_active,
    log_bet_placement,
    place_bet,
    wait_until_bet_slip_cleared,
)
from bet365.application.notifications import (
    NullNotifier,
    SignalSessionStats,
    format_bet_slip_busy,
    format_bet_slip_waiting,
    format_match_opened,
    format_signal_dequeued,
    format_signal_error,
    format_signal_expired,
    format_ws_connected,
    format_ws_fatal_error,
    format_ws_reconnecting,
    format_ws_signal,
)
from bet365.application.ports import (
    BrowserOperationError,
    BrowserSession,
    Notifier,
    PartnerSignalStream,
)
from bet365.domain.account import apply_bet365_domain
from bet365.domain.bet_signal import (
    DEFAULT_MAX_SIGNAL_AGE_SECONDS,
    BetPlacementStatus,
    BetSignal,
    BetSignalRepository,
    BetSignalStorageError,
    BetStreamEventKind,
    PartnerStreamEvent,
    PartnerStreamFatalError,
    StreamBetEvent,
    StreamConnectedEvent,
    StreamReconnectingEvent,
)
from bet365.domain.partner_api import PartnerApiError, PartnerSystem

logger = logging.getLogger(__name__)


def _format_systems(systems: tuple[PartnerSystem, ...]) -> str:
    return ", ".join(f"{system.id} ({system.name})" for system in systems) or "(немає)"


def _format_bet_signal(kind: BetStreamEventKind, signal: BetSignal) -> str:
    odds_label = f"{signal.odds}" if signal.odds is not None else "-"
    parts = [
        f"[{kind}] #{signal.id}",
        f"{signal.home} - {signal.away}",
        f"{signal.bet} ({signal.bet_name})",
        f"коеф: {odds_label}",
    ]
    if signal.bet_link:
        parts.append(f"link: {signal.bet_link}")
    if signal.result is not None:
        parts.append(f"результат: {signal.result}")
    return " | ".join(parts)


class BetSignalWatcher:
    def __init__(
        self,
        *,
        account_id: int,
        account_domain: str | None,
        api_token: str,
        systems: tuple[int, ...],
        stake_amount: str,
        session: BrowserSession,
        bet_repository: BetSignalRepository,
        signal_stream: PartnerSignalStream,
        notifier: Notifier | None = None,
        max_signal_age_seconds: int = DEFAULT_MAX_SIGNAL_AGE_SECONDS,
    ) -> None:
        self._account_id = account_id
        self._account_domain = account_domain
        self._api_token = api_token
        self._systems = systems
        self._stake_amount = stake_amount
        self._session = session
        self._bet_repository = bet_repository
        self._signal_stream = signal_stream
        self._notifier = notifier or NullNotifier()
        self._max_signal_age_seconds = max_signal_age_seconds
        self._stats = SignalSessionStats()
        self._login_ready = asyncio.Event()
        self._link_queue: asyncio.Queue[int] = asyncio.Queue()
        self._pending_signals: dict[int, BetSignal] = {}
        self._active_signal_id: int | None = None
        self._tasks: list[asyncio.Task[None]] = []

    @property
    def stats(self) -> SignalSessionStats:
        return self._stats

    def notify_login_ready(self) -> None:
        self._login_ready.set()

    def _on_task_done(self, task: asyncio.Task[None]) -> None:
        if task.cancelled() or self._session.is_closed:
            return
        error = task.exception()
        if error is not None:
            logger.error(
                "Фонова задача BetSignalWatcher завершилася з помилкою",
                exc_info=error,
            )

    async def __aenter__(self) -> Self:
        self._tasks = [
            asyncio.create_task(self._consume_stream()),
            asyncio.create_task(self._open_queued_links()),
        ]
        for task in self._tasks:
            task.add_done_callback(self._on_task_done)
        return self

    async def __aexit__(self, *_: object) -> None:
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    async def _record_expired_signal(
        self,
        signal: BetSignal,
        now: datetime,
    ) -> None:
        await self._bet_repository.record_placement(
            self._account_id,
            signal.id,
            BetPlacementStatus.EXPIRED,
        )
        self._stats.record_outcome(signal.id, BetPlacementStatus.EXPIRED)
        age = signal.age_seconds(now)
        logger.info(
            "Сигнал #%s пропущено - застарів (%.0f с > %s с)",
            signal.id,
            age,
            self._max_signal_age_seconds,
        )
        await self._notifier.notify(
            format_signal_expired(signal, age, self._max_signal_age_seconds)
        )

    async def _consume_stream(self) -> None:
        try:
            async for event in self._signal_stream.stream_bets(
                self._api_token, self._systems
            ):
                if self._session.is_closed:
                    break
                try:
                    await self._handle_stream_event(event)
                except (BetSignalStorageError, OSError, RuntimeError, ValueError):
                    if not self._session.is_closed:
                        logger.exception("Помилка обробки події WebSocket")
        except PartnerStreamFatalError as error:
            if not self._session.is_closed:
                code_suffix = f" ({error.code})" if error.code else ""
                logger.error(
                    "Фатальна помилка WebSocket%s: %s",
                    code_suffix,
                    error.message,
                )
                await self._notifier.notify(
                    format_ws_fatal_error(error.message, code=error.code)
                )
        except (PartnerApiError, OSError, RuntimeError):
            if not self._session.is_closed:
                logger.exception("Неочікувана зупинка фонового потоку WebSocket")

    async def _handle_stream_event(self, event: PartnerStreamEvent) -> None:
        match event:
            case StreamConnectedEvent(systems=systems):
                logger.info(
                    "WebSocket підключено | Системи: %s",
                    _format_systems(systems),
                )
                await self._notifier.notify(format_ws_connected(systems))
            case StreamReconnectingEvent(reason=reason, delay_seconds=delay_seconds):
                logger.warning(
                    "WebSocket відключено (%s) - повторне підключення через %.0f с",
                    reason,
                    delay_seconds,
                )
                await self._notifier.notify(
                    format_ws_reconnecting(reason, delay_seconds)
                )
            case StreamBetEvent(kind=kind, signal=signal):
                await self._handle_bet_event(kind, signal)

    async def _handle_bet_event(
        self, kind: BetStreamEventKind, signal: BetSignal
    ) -> None:
        state = await self._bet_repository.upsert(self._account_id, signal)
        if self._session.is_closed:
            return
        self._stats.record_event(signal)
        logger.info(
            "%s | унікальних матчів: %s (подій WS: %s)",
            _format_bet_signal(kind, signal),
            self._stats.unique_count,
            self._stats.total_events,
        )
        await self._notifier.notify(
            format_ws_signal(
                kind,
                signal,
                unique_count=self._stats.unique_count,
                total_events=self._stats.total_events,
            )
        )

        existing = self._pending_signals.get(signal.id)
        if existing is not None:
            if signal.result is not None or state.is_handled:
                self._pending_signals.pop(signal.id, None)
                logger.info(
                    "Сигнал #%s знято з черги до відкриття (вже розраховано або оброблено)",
                    signal.id,
                )
                await self._notifier.notify(format_signal_dequeued(signal.id))
                return
            merged_link = (signal.bet_link or "").strip() or existing.bet_link
            self._pending_signals[signal.id] = replace(signal, bet_link=merged_link)
            return

        if signal.id == self._active_signal_id:
            return

        raw_link = (signal.bet_link or "").strip()
        if not raw_link or signal.result is not None or state.is_handled:
            return

        now = datetime.now(UTC)
        if signal.is_expired(now, self._max_signal_age_seconds):
            await self._record_expired_signal(signal, now)
            return

        self._pending_signals[signal.id] = signal
        await self._link_queue.put(signal.id)

    async def _open_queued_links(self) -> None:
        try:
            await self._login_ready.wait()
            while not self._session.is_closed:
                signal_id = await self._link_queue.get()
                try:
                    if self._session.is_closed:
                        break
                    await self._process_queued_signal(signal_id)
                except (
                    BrowserOperationError,
                    BetSignalStorageError,
                    OSError,
                    RuntimeError,
                    ValueError,
                ) as error:
                    if not self._session.is_closed:
                        self._stats.record_error(signal_id)
                        logger.exception(
                            "Помилка обробки сигналу #%s у браузері",
                            signal_id,
                        )
                        await self._notifier.notify(
                            format_signal_error(signal_id, str(error))
                        )
                finally:
                    self._link_queue.task_done()
        except (BrowserOperationError, BetSignalStorageError, OSError, RuntimeError):
            if not self._session.is_closed:
                logger.exception("Неочікувана зупинка фонової черги відкриття сигналів")

    async def _process_queued_signal(self, signal_id: int) -> None:
        queued_signal = self._pending_signals.get(signal_id)
        if queued_signal is None:
            return
        if queued_signal.result is not None:
            self._pending_signals.pop(signal_id, None)
            return

        now = datetime.now(UTC)
        if queued_signal.is_expired(now, self._max_signal_age_seconds):
            self._pending_signals.pop(signal_id, None)
            await self._record_expired_signal(queued_signal, now)
            return

        # Чекаємо завершення попереднього купона до 20 с, щоб не скинути вкладку і не зібрати експрес
        if await is_bet_slip_active(self._session):
            logger.info(
                "Купон активний - очікування його закриття (до %.0f с) перед відкриттям матчу #%s",
                BET_SLIP_CLEAR_TIMEOUT_SECONDS,
                signal_id,
            )
            await self._notifier.notify(
                format_bet_slip_waiting(signal_id, BET_SLIP_CLEAR_TIMEOUT_SECONDS)
            )
            cleared = await wait_until_bet_slip_cleared(self._session)
            if self._session.is_closed:
                return
            if not cleared:
                skipped = self._pending_signals.pop(signal_id, None)
                if skipped is not None and skipped.result is None:
                    await self._bet_repository.record_placement(
                        self._account_id,
                        skipped.id,
                        BetPlacementStatus.SLIP_BUSY,
                    )
                    self._stats.record_outcome(skipped.id, BetPlacementStatus.SLIP_BUSY)
                    logger.warning(
                        "Купон досі активний після %.0f с (поле суми видиме) - сигнал #%s пропущено, щоб не зібрати експрес",
                        BET_SLIP_CLEAR_TIMEOUT_SECONDS,
                        skipped.id,
                    )
                    await self._notifier.notify(
                        format_bet_slip_busy(skipped.id, BET_SLIP_CLEAR_TIMEOUT_SECONDS)
                    )
                return

        signal = self._pending_signals.pop(signal_id, None)
        if signal is None or signal.result is not None:
            return

        now = datetime.now(UTC)
        if signal.is_expired(now, self._max_signal_age_seconds):
            await self._record_expired_signal(signal, now)
            return

        raw_link = (signal.bet_link or "").strip()
        if not raw_link:
            return

        target_url = apply_bet365_domain(raw_link, self._account_domain)
        self._active_signal_id = signal.id
        try:
            await self._session.open_page(target_url)
            if self._session.is_closed:
                return
            await self._bet_repository.mark_opened(
                self._account_id,
                signal.id,
                datetime.now(UTC),
            )
            self._stats.record_opened(signal.id)
            logger.info("Відкрито матч #%s: %s", signal.id, target_url)
            await self._notifier.notify(
                format_match_opened(
                    f"#{signal.id}",
                    target_url,
                    match_title=f"{signal.home} - {signal.away}",
                )
            )

            result = await place_bet(
                self._session,
                bet_name=signal.bet_name,
                stake_amount=self._stake_amount,
                notifier=self._notifier,
                label=f"#{signal.id} ({signal.bet_name})",
            )
            if result.status is not None:
                placed_at = (
                    datetime.now(UTC)
                    if result.status is BetPlacementStatus.PLACED
                    else None
                )
                await self._bet_repository.record_placement(
                    self._account_id,
                    signal.id,
                    result.status,
                    placed_at=placed_at,
                )
                self._stats.record_outcome(signal.id, result.status)
                if not self._session.is_closed:
                    log_bet_placement(
                        f"Ставка #{signal.id} ({signal.bet_name})",
                        result,
                    )
        finally:
            self._active_signal_id = None
