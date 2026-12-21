import asyncio
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from loguru import logger

from bet365.application.ports import (
    BrowserOperationError,
    BrowserSession,
    ElementNotFoundError,
)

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

type BetPreparationStatus = Literal[
    "bet_placed",
    "selection_not_found",
    "selection_blocked",
    "stake_input_not_found",
    "place_bet_button_not_found",
    "session_closed",
]


@dataclass(frozen=True)
class BetPreparationResult:
    status: BetPreparationStatus
    stake_amount: str


def format_stake_amount(amount: Decimal) -> str:
    normalized = amount.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def log_bet_preparation(label: str, result: BetPreparationResult) -> None:
    if result.status == "bet_placed":
        logger.info(
            "{}: обрано, введено суму {} та натиснуто кнопку розміщення ставки",
            label,
            result.stake_amount,
        )
    elif result.status == "selection_not_found":
        logger.warning("{}: блок вибору не знайдено у маркеті 1777", label)
    elif result.status == "selection_blocked":
        logger.warning(
            "{}: зробити ставку неможливо - вибір заблоковано (наявний ::after)",
            label,
        )
    elif result.status == "stake_input_not_found":
        logger.warning("{}: поле суми (StakeValue) не знайдено", label)
    elif result.status == "place_bet_button_not_found":
        logger.warning(
            "{}: суму {} введено, але кнопку розміщення ставки (PlaceBetButton_TopRow) не знайдено",
            label,
            result.stake_amount,
        )


async def is_bet_slip_active(session: BrowserSession) -> bool:
    if session.is_closed:
        return False
    try:
        return await session.count(STAKE_INPUT_SELECTOR) > 0
    except (BrowserOperationError, OSError) as error:
        if not session.is_closed:
            logger.debug("Тимчасова помилка перевірки стану купона: {}", error)
        return False


async def wait_until_bet_slip_cleared(session: BrowserSession) -> None:
    while not session.is_closed:
        if not await is_bet_slip_active(session):
            return
        await asyncio.sleep(BET_SLIP_CLEAR_POLL_SECONDS)


async def prepare_bet_slip(
    session: BrowserSession,
    *,
    bet_name: str,
    stake_amount: str,
) -> BetPreparationResult:
    if session.is_closed:
        return BetPreparationResult(status="session_closed", stake_amount=stake_amount)

    selection_label = bet_name.strip()
    if not selection_label:
        return BetPreparationResult(
            status="selection_not_found",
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
        return BetPreparationResult(status="session_closed", stake_amount=stake_amount)
    if has_after is None:
        return BetPreparationResult(
            status="selection_not_found",
            stake_amount=stake_amount,
        )
    if has_after:
        return BetPreparationResult(
            status="selection_blocked",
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
        return BetPreparationResult(status="session_closed", stake_amount=stake_amount)
    if not clicked:
        return BetPreparationResult(
            status="selection_not_found",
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
            return BetPreparationResult(
                status="session_closed",
                stake_amount=stake_amount,
            )
        return BetPreparationResult(
            status="stake_input_not_found",
            stake_amount=stake_amount,
        )

    if session.is_closed:
        return BetPreparationResult(status="session_closed", stake_amount=stake_amount)

    placed = await session.click_if_visible(
        PLACE_BET_BUTTON_SELECTOR,
        timeout_ms=PLACE_BET_BUTTON_TIMEOUT_MS,
    )
    if session.is_closed:
        return BetPreparationResult(status="session_closed", stake_amount=stake_amount)
    if not placed:
        return BetPreparationResult(
            status="place_bet_button_not_found",
            stake_amount=stake_amount,
        )

    return BetPreparationResult(status="bet_placed", stake_amount=stake_amount)
