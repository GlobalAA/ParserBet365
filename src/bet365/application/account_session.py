import asyncio
import logging
import random
import re
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from bet365.application.notifications import (
    NullNotifier,
    format_login_aborted,
    format_login_succeeded,
    format_manual_login_required,
    format_start_page_opened,
)
from bet365.application.ports import (
    BrowserLauncher,
    BrowserOperationError,
    BrowserSession,
    ElementNotFoundError,
    Notifier,
    SecretCipher,
)
from bet365.domain.account import Account, apply_bet365_domain
from bet365.domain.proxy import parse_proxy

logger = logging.getLogger(__name__)

GOOGLE_HOME_URL = "https://www.google.com"
GOOGLE_SEARCH_URL = "https://www.google.com/search?q=bet365"
STEP_DELAY_RANGE_SECONDS = (1.0, 2.0)
COOKIE_BANNER_SELECTOR = "div.rcc-f"
COOKIE_ACCEPT_BUTTON_SELECTOR = "button.rcc-4"
HEADER_BANNER_SELECTOR = "[role='banner']"
HEADER_BUTTON_SELECTOR = "button"
HEADER_LAST_BUTTON_SVG_SELECTOR = "button >> nth=-1 >> svg"
HEADER_MIN_BUTTONS = 2
HEADER_READ_TIMEOUT_MS = 1_000
INITIAL_AUTH_CHECK_TIMEOUT_SECONDS = 4.0
LOGIN_CONFIRM_TIMEOUT_SECONDS = 15.0
LOGIN_POLL_INTERVAL_SECONDS = 0.25
MANUAL_LOGIN_POLL_INTERVAL_SECONDS = 1.0
LOGIN_TEXT_INPUT_SELECTOR = "input:is([type='text' i], [type='email' i], :not([type]))"
LOGIN_PASSWORD_INPUT_SELECTOR = "input[type='password' i]"
LOGIN_MODAL_SELECTOR = (
    f"[class*='slm2-']:has({LOGIN_TEXT_INPUT_SELECTOR})"
    f":has({LOGIN_PASSWORD_INPUT_SELECTOR}):visible"
)

_BALANCE_NUMBER_PATTERN = re.compile(r"\d+(?:[\s\u00a0.,]\d+)*")


@dataclass(frozen=True)
class AccountSessionData:
    email: str
    balance: Decimal


def parse_balance(raw: str) -> Decimal | None:
    match = _BALANCE_NUMBER_PATTERN.search(raw)
    if match is None:
        return None

    compact = re.sub(r"[\s\u00a0]+", "", match.group(0))
    if "," in compact and "." in compact:
        if compact.rfind(",") > compact.rfind("."):
            normalized = compact.replace(".", "").replace(",", ".")
        else:
            normalized = compact.replace(",", "")
    elif "," in compact:
        if compact.count(",") == 1:
            integer_part, frac_part = compact.split(",", 1)
            if len(frac_part) == 3 and integer_part != "0":
                normalized = integer_part + frac_part
            else:
                normalized = f"{integer_part}.{frac_part}"
        else:
            normalized = compact.replace(",", "")
    elif compact.count(".") > 1:
        normalized = compact.replace(".", "")
    else:
        normalized = compact

    try:
        return Decimal(normalized)
    except InvalidOperation:
        return None


async def _count_logged_in_header_buttons(session: BrowserSession) -> int | None:
    button_count = await session.count(
        HEADER_BUTTON_SELECTOR,
        container_selector=HEADER_BANNER_SELECTOR,
    )
    if button_count < HEADER_MIN_BUTTONS:
        return None

    svg_count = await session.count(
        HEADER_LAST_BUTTON_SVG_SELECTOR,
        container_selector=HEADER_BANNER_SELECTOR,
    )
    if svg_count < 1:
        return None

    return button_count


async def _read_logged_in_account(
    session: BrowserSession,
    email: str,
) -> AccountSessionData | None:
    button_count = await _count_logged_in_header_buttons(session)
    if button_count is None:
        return None

    balance_text = await session.get_text(
        HEADER_BUTTON_SELECTOR,
        index=button_count - 2,
        container_selector=HEADER_BANNER_SELECTOR,
        timeout_ms=HEADER_READ_TIMEOUT_MS,
    )
    if balance_text is None:
        return None

    balance = parse_balance(balance_text)
    if balance is None:
        return None

    return AccountSessionData(email=email, balance=balance)


async def _wait_for_logged_in_account(
    session: BrowserSession,
    email: str,
    *,
    timeout_seconds: float,
) -> AccountSessionData | None:
    if not await session.is_visible(
        HEADER_BUTTON_SELECTOR,
        index=-1,
        container_selector=HEADER_BANNER_SELECTOR,
    ):
        return None

    deadline = time.monotonic() + timeout_seconds
    while not session.is_closed:
        account_data = await _read_logged_in_account(session, email)
        if account_data is not None:
            return account_data
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(LOGIN_POLL_INTERVAL_SECONDS)

    return None


async def _perform_login(
    session: BrowserSession,
    email: str,
    password: str,
) -> bool:
    if await _count_logged_in_header_buttons(session) is not None:
        return True

    if not await session.click_if_visible(
        HEADER_BUTTON_SELECTOR,
        index=-1,
        container_selector=HEADER_BANNER_SELECTOR,
    ):
        return False

    try:
        await session.type_text(
            LOGIN_TEXT_INPUT_SELECTOR,
            email,
            container_selector=LOGIN_MODAL_SELECTOR,
            container_index=-1,
            clear_first=True,
        )
        await session.type_text(
            LOGIN_PASSWORD_INPUT_SELECTOR,
            password,
            container_selector=LOGIN_MODAL_SELECTOR,
            container_index=-1,
            clear_first=True,
            press_enter=True,
        )
    except ElementNotFoundError:
        return False

    return True


@asynccontextmanager
async def launch_account_session(
    account: Account,
    browser: BrowserLauncher,
    cipher: SecretCipher,
) -> AsyncGenerator[BrowserSession]:
    profile_dir = Path(account.profile_path)
    proxy = (
        parse_proxy(cipher.decrypt(account.encrypted_proxy))
        if account.encrypted_proxy
        else None
    )
    async with browser.launch(profile_dir, proxy=proxy) as session:
        yield session


async def open_and_login_account(
    session: BrowserSession,
    *,
    account: Account,
    cipher: SecretCipher,
    start_url: str,
    notifier: Notifier | None = None,
) -> AccountSessionData | None:
    active_notifier = notifier or NullNotifier()
    password = cipher.decrypt(account.encrypted_password)
    target_start_url = apply_bet365_domain(start_url, account.domain)
    navigation_steps = (GOOGLE_HOME_URL, GOOGLE_SEARCH_URL, target_start_url)
    for index, url in enumerate(navigation_steps):
        await session.open_page(url)
        if index < len(navigation_steps) - 1:
            await asyncio.sleep(random.uniform(*STEP_DELAY_RANGE_SECONDS))

    if not session.is_closed:
        await active_notifier.notify(
            format_start_page_opened(account.email, target_start_url)
        )

    await session.click_if_visible(
        COOKIE_ACCEPT_BUTTON_SELECTOR,
        container_selector=COOKIE_BANNER_SELECTOR,
    )
    account_data = await _wait_for_logged_in_account(
        session,
        account.email,
        timeout_seconds=INITIAL_AUTH_CHECK_TIMEOUT_SECONDS,
    )
    if account_data is None:
        login_ok = await _perform_login(session, account.email, password)
        if login_ok:
            account_data = await _wait_for_logged_in_account(
                session,
                account.email,
                timeout_seconds=LOGIN_CONFIRM_TIMEOUT_SECONDS,
            )
    return account_data


async def wait_for_manual_login(
    session: BrowserSession,
    email: str,
) -> AccountSessionData | None:
    while not session.is_closed:
        try:
            account_data = await _read_logged_in_account(session, email)
        except (BrowserOperationError, OSError) as error:
            if session.is_closed:
                return None
            logger.debug(
                "Тимчасова помилка під час очікування ручного входу: %s",
                error,
            )
            account_data = None

        if account_data is not None:
            return account_data
        await asyncio.sleep(MANUAL_LOGIN_POLL_INTERVAL_SECONDS)

    return None


async def ensure_account_logged_in(
    session: BrowserSession,
    *,
    account: Account,
    cipher: SecretCipher,
    start_url: str,
    notifier: Notifier | None = None,
) -> AccountSessionData | None:
    active_notifier = notifier or NullNotifier()
    account_data = await open_and_login_account(
        session,
        account=account,
        cipher=cipher,
        start_url=start_url,
        notifier=active_notifier,
    )
    manual_login = False
    if account_data is None and not session.is_closed:
        manual_login = True
        logger.warning(
            "Не вдалося виконати автоматичний логін для акаунта: %s - очікування ручного входу",
            account.email,
        )
        await active_notifier.notify(format_manual_login_required(account.email))
        account_data = await wait_for_manual_login(session, account.email)

    if account_data is not None and not session.is_closed:
        logger.info(
            "Залогінений акаунт: %s | Баланс: %s",
            account_data.email,
            account_data.balance,
        )
        await active_notifier.notify(
            format_login_succeeded(
                account_data.email,
                account_data.balance,
                manual=manual_login,
            )
        )
    elif account_data is None:
        await active_notifier.notify(format_login_aborted(account.email))
    return account_data
