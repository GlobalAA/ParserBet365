import asyncio
import logging
import time
from dataclasses import dataclass
from decimal import Decimal

from bet365.application.notifications import (
    NullNotifier,
    format_bet_placement_result,
    format_market_expanded,
    format_place_bet_clicked,
    format_selection_clicked,
    format_stake_entered,
)
from bet365.application.ports import (
    BrowserOperationError,
    BrowserSession,
    ElementNotFoundError,
    Notifier,
)
from bet365.domain.bet_signal import BetPlacementStatus

logger = logging.getLogger(__name__)

MARKET_GROUP_SELECTOR = "div[data-market-group-id='1777']"
MARKET_SELECTION_SELECTOR = "div"
MARKET_SELECTION_INDEX = -1
MARKET_LABEL_SELECTOR = "span"
MARKET_WAIT_TIMEOUT_MS = 10_000
MARKET_EXPAND_DIV_SELECTOR = "div:not(:has(*)):visible"
MARKET_EXPAND_DIV_INDEX = 0
MARKET_EXPAND_TIMEOUT_MS = 3_000
MARKET_RETRY_WAIT_TIMEOUT_MS = 5_000

STAKE_INPUT_SELECTOR = (
    ".bsf-StakeBox_StakeValue.bsf-StakeBox_StakeValue-input:visible, "
    "[placeholder][class*='bsf-' i][class*='StakeValue' i]:visible"
)
STAKE_INPUT_TIMEOUT_MS = 5_000
PLACE_BET_BUTTON_SELECTOR = (
    ".bsf-PlaceBetButton_TopRow:visible, "
    "[class*='bsf-' i][class*='PlaceBetButton' i][class*='TopRow' i]:visible"
)
PLACE_BET_BUTTON_TIMEOUT_MS = 5_000
BET_SLIP_CLEAR_POLL_SECONDS = 0.5
BET_SLIP_CLEAR_TIMEOUT_SECONDS = 20.0


@dataclass(frozen=True)
class BetPlacementResult:
    status: BetPlacementStatus | None
    stake_amount: str


def format_stake_amount(amount: Decimal) -> str:
    normalized = amount.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def log_bet_placement(label: str, result: BetPlacementResult) -> None:
    match result.status:
        case BetPlacementStatus.PLACED:
            logger.info(
                "%s: ставку на суму %s підтверджено (поле суми зникло з купона)",
                label,
                result.stake_amount,
            )
        case BetPlacementStatus.SELECTION_NOT_FOUND:
            logger.warning("%s: блок вибору не знайдено у маркеті 1777", label)
        case BetPlacementStatus.SELECTION_BLOCKED:
            logger.warning(
                "%s: зробити ставку неможливо - вибір заблоковано (наявний ::after)",
                label,
            )
        case BetPlacementStatus.STAKE_INPUT_NOT_FOUND:
            logger.warning("%s: поле суми (StakeValue) не знайдено", label)
        case BetPlacementStatus.PLACE_BET_BUTTON_NOT_FOUND:
            logger.warning(
                "%s: суму %s введено, але кнопку розміщення ставки (PlaceBetButton_TopRow) не знайдено",
                label,
                result.stake_amount,
            )
        case BetPlacementStatus.SLIP_TIMEOUT:
            logger.warning(
                "%s: кнопку ставки натиснуто, але поле суми досі видиме після %.0f с",
                label,
                BET_SLIP_CLEAR_TIMEOUT_SECONDS,
            )
        case _:
            return


async def is_bet_slip_active(session: BrowserSession) -> bool:
    if session.is_closed:
        return False
    try:
        return await session.count(STAKE_INPUT_SELECTOR) > 0
    except (BrowserOperationError, OSError) as error:
        if not session.is_closed:
            logger.debug("Тимчасова помилка перевірки стану купона: %s", error)
        return False


async def wait_until_bet_slip_cleared(
    session: BrowserSession,
    *,
    timeout_seconds: float = BET_SLIP_CLEAR_TIMEOUT_SECONDS,
) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while not session.is_closed:
        if not await is_bet_slip_active(session):
            return True
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(BET_SLIP_CLEAR_POLL_SECONDS)
    return False


async def _find_selection_after_state(
    session: BrowserSession,
    selection_label: str,
    *,
    timeout_ms: int,
) -> bool | None:
    return await session.has_pseudo_element(
        MARKET_SELECTION_SELECTOR,
        "::after",
        index=MARKET_SELECTION_INDEX,
        container_selector=MARKET_GROUP_SELECTOR,
        has_child_selector=MARKET_LABEL_SELECTOR,
        has_child_exact_text=selection_label,
        timeout_ms=timeout_ms,
    )


async def place_bet(
    session: BrowserSession,
    *,
    bet_name: str,
    stake_amount: str,
    notifier: Notifier | None = None,
    label: str = "",
) -> BetPlacementResult:
    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)

    active_notifier = notifier or NullNotifier()
    selection_label = bet_name.strip()
    display_label = label or selection_label or "ставка"

    async def _finish(status: BetPlacementStatus) -> BetPlacementResult:
        if not session.is_closed:
            await active_notifier.notify(
                format_bet_placement_result(
                    display_label,
                    status,
                    stake_amount,
                    slip_timeout_seconds=BET_SLIP_CLEAR_TIMEOUT_SECONDS,
                )
            )
        return BetPlacementResult(status=status, stake_amount=stake_amount)

    if not selection_label:
        return await _finish(BetPlacementStatus.SELECTION_NOT_FOUND)

    has_after = await _find_selection_after_state(
        session,
        selection_label,
        timeout_ms=MARKET_WAIT_TIMEOUT_MS,
    )
    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)

    if has_after is None:
        expanded = await session.click_if_visible(
            MARKET_EXPAND_DIV_SELECTOR,
            index=MARKET_EXPAND_DIV_INDEX,
            container_selector=MARKET_GROUP_SELECTOR,
            has_non_empty_text=True,
            timeout_ms=MARKET_EXPAND_TIMEOUT_MS,
        )
        if session.is_closed:
            return BetPlacementResult(status=None, stake_amount=stake_amount)
        if expanded:
            logger.info(
                "%s: маркет 1777 розкрито - повторний пошук вибору %s",
                display_label,
                selection_label,
            )
            await active_notifier.notify(
                format_market_expanded(display_label, selection_label)
            )
            has_after = await _find_selection_after_state(
                session,
                selection_label,
                timeout_ms=MARKET_RETRY_WAIT_TIMEOUT_MS,
            )
            if session.is_closed:
                return BetPlacementResult(status=None, stake_amount=stake_amount)

    if has_after is None:
        return await _finish(BetPlacementStatus.SELECTION_NOT_FOUND)
    if has_after:
        return await _finish(BetPlacementStatus.SELECTION_BLOCKED)

    clicked = await session.click_if_visible(
        MARKET_SELECTION_SELECTOR,
        index=MARKET_SELECTION_INDEX,
        container_selector=MARKET_GROUP_SELECTOR,
        has_child_selector=MARKET_LABEL_SELECTOR,
        has_child_exact_text=selection_label,
        timeout_ms=MARKET_WAIT_TIMEOUT_MS,
    )
    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)
    if not clicked:
        return await _finish(BetPlacementStatus.SELECTION_NOT_FOUND)

    await active_notifier.notify(
        format_selection_clicked(display_label, selection_label)
    )

    try:
        await session.type_text(
            STAKE_INPUT_SELECTOR,
            stake_amount,
            timeout_ms=STAKE_INPUT_TIMEOUT_MS,
            clear_first=True,
        )
    except ElementNotFoundError:
        if session.is_closed:
            return BetPlacementResult(status=None, stake_amount=stake_amount)
        return await _finish(BetPlacementStatus.STAKE_INPUT_NOT_FOUND)

    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)

    await active_notifier.notify(format_stake_entered(display_label, stake_amount))

    placed = await session.click_if_visible(
        PLACE_BET_BUTTON_SELECTOR,
        timeout_ms=PLACE_BET_BUTTON_TIMEOUT_MS,
    )
    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)
    if not placed:
        return await _finish(BetPlacementStatus.PLACE_BET_BUTTON_NOT_FOUND)

    await active_notifier.notify(format_place_bet_clicked(display_label, stake_amount))

    confirmed = await wait_until_bet_slip_cleared(session)
    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)
    if not confirmed:
        return await _finish(BetPlacementStatus.SLIP_TIMEOUT)

    return await _finish(BetPlacementStatus.PLACED)
