import asyncio
import logging
import time
from dataclasses import dataclass
from decimal import Decimal

from bet365.application.ports import (
    BrowserOperationError,
    BrowserSession,
    ElementNotFoundError,
)
from bet365.domain.bet_signal import BetPlacementStatus

logger = logging.getLogger(__name__)

MARKET_GROUP_SELECTOR = "div[data-market-group-id='1777']"
MARKET_SELECTION_SELECTOR = "div"
MARKET_SELECTION_INDEX = -1
MARKET_LABEL_SELECTOR = "span"
MARKET_WAIT_TIMEOUT_MS = 10_000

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


async def place_bet(
    session: BrowserSession,
    *,
    bet_name: str,
    stake_amount: str,
) -> BetPlacementResult:
    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)

    selection_label = bet_name.strip()
    if not selection_label:
        return BetPlacementResult(
            status=BetPlacementStatus.SELECTION_NOT_FOUND,
            stake_amount=stake_amount,
        )

    has_after = await session.has_pseudo_element(
        MARKET_SELECTION_SELECTOR,
        "::after",
        index=MARKET_SELECTION_INDEX,
        container_selector=MARKET_GROUP_SELECTOR,
        has_child_selector=MARKET_LABEL_SELECTOR,
        has_child_exact_text=selection_label,
        timeout_ms=MARKET_WAIT_TIMEOUT_MS,
    )
    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)
    if has_after is None:
        return BetPlacementResult(
            status=BetPlacementStatus.SELECTION_NOT_FOUND,
            stake_amount=stake_amount,
        )
    if has_after:
        return BetPlacementResult(
            status=BetPlacementStatus.SELECTION_BLOCKED,
            stake_amount=stake_amount,
        )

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
        return BetPlacementResult(
            status=BetPlacementStatus.SELECTION_NOT_FOUND,
            stake_amount=stake_amount,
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
        return BetPlacementResult(
            status=BetPlacementStatus.STAKE_INPUT_NOT_FOUND,
            stake_amount=stake_amount,
        )

    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)

    placed = await session.click_if_visible(
        PLACE_BET_BUTTON_SELECTOR,
        timeout_ms=PLACE_BET_BUTTON_TIMEOUT_MS,
    )
    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)
    if not placed:
        return BetPlacementResult(
            status=BetPlacementStatus.PLACE_BET_BUTTON_NOT_FOUND,
            stake_amount=stake_amount,
        )

    confirmed = await wait_until_bet_slip_cleared(session)
    if session.is_closed:
        return BetPlacementResult(status=None, stake_amount=stake_amount)
    if not confirmed:
        return BetPlacementResult(
            status=BetPlacementStatus.SLIP_TIMEOUT,
            stake_amount=stake_amount,
        )

    return BetPlacementResult(
        status=BetPlacementStatus.PLACED,
        stake_amount=stake_amount,
    )
