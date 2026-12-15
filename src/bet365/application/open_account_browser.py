import asyncio
import random
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from bet365.application.ports import (
    BrowserLauncher,
    BrowserSession,
    ElementNotFoundError,
    SecretCipher,
)
from bet365.domain.account import (
    AccountRepository,
    NoAccountsError,
    apply_bet365_domain,
)
from bet365.domain.proxy import parse_proxy

GOOGLE_HOME_URL = "https://www.google.com"
GOOGLE_SEARCH_URL = "https://www.google.com/search?q=bet365"
STEP_DELAY_RANGE_SECONDS = (1.0, 2.0)
COOKIE_BANNER_SELECTOR = "div.rcc-f"
COOKIE_ACCEPT_BUTTON_SELECTOR = "button.rcc-4"
LOGGED_IN_HEADER_SELECTOR = ".hrm-11"
LOGGED_IN_HEADER_EXPECTED_COUNT = 2
USER_ICON_SVG_SELECTOR = "svg"
LOGIN_BUTTON_SELECTOR = ".hrm-a7.hrm-20 > button.hrm-206 > .hrm-ec7"
LOGIN_FORM_SELECTOR = ".slm2-e"
LOGIN_INPUT_SELECTOR = "input"
LOGIN_SUBMIT_BUTTON_SELECTOR = "button.slm2-7:has(span.slm2-f4)"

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


class OpenAccountBrowser:
    def __init__(
        self,
        repository: AccountRepository,
        browser: BrowserLauncher,
        cipher: SecretCipher,
    ) -> None:
        self._repository = repository
        self._browser = browser
        self._cipher = cipher

    async def _read_logged_in_account(
        self,
        session: BrowserSession,
        email: str,
    ) -> AccountSessionData | None:
        if not await session.is_visible(LOGGED_IN_HEADER_SELECTOR):
            return None

        if (
            await session.count(LOGGED_IN_HEADER_SELECTOR)
            != LOGGED_IN_HEADER_EXPECTED_COUNT
        ):
            return None

        svg_count = await session.count(
            USER_ICON_SVG_SELECTOR,
            container_selector=LOGGED_IN_HEADER_SELECTOR,
            container_index=1,
        )
        if svg_count < 1:
            return None

        balance_text = await session.get_text(LOGGED_IN_HEADER_SELECTOR, index=0)
        if balance_text is None:
            return None

        balance = parse_balance(balance_text)
        if balance is None:
            return None

        return AccountSessionData(email=email, balance=balance)

    async def _perform_login(
        self,
        session: BrowserSession,
        email: str,
        password: str,
    ) -> bool:
        if not await session.click_if_visible(LOGIN_BUTTON_SELECTOR, index=-1):
            return False

        try:
            await session.type_text(
                LOGIN_INPUT_SELECTOR,
                email,
                container_selector=LOGIN_FORM_SELECTOR,
                clear_first=True,
            )
            await session.type_text(
                LOGIN_INPUT_SELECTOR,
                password,
                container_selector=LOGIN_FORM_SELECTOR,
                index=1,
                clear_first=True,
            )
            await session.click(LOGIN_SUBMIT_BUTTON_SELECTOR)
        except ElementNotFoundError:
            return False

        return True

    async def execute(
        self,
        start_url: str,
        *,
        on_account_data: Callable[[AccountSessionData], None] | None = None,
        on_login_failed: Callable[[str], None] | None = None,
    ) -> AccountSessionData | None:
        account = await self._repository.get_first()
        if account is None:
            raise NoAccountsError

        profile_dir = Path(account.profile_path)
        password = self._cipher.decrypt(account.encrypted_password)
        proxy = (
            parse_proxy(self._cipher.decrypt(account.encrypted_proxy))
            if account.encrypted_proxy
            else None
        )
        target_start_url = apply_bet365_domain(start_url, account.domain)
        navigation_steps = (GOOGLE_HOME_URL, GOOGLE_SEARCH_URL, target_start_url)

        async with self._browser.launch(profile_dir, proxy=proxy) as session:
            for index, url in enumerate(navigation_steps):
                await session.open_page(url)
                if index < len(navigation_steps) - 1:
                    await asyncio.sleep(random.uniform(*STEP_DELAY_RANGE_SECONDS))
            await session.click_if_visible(
                COOKIE_ACCEPT_BUTTON_SELECTOR,
                container_selector=COOKIE_BANNER_SELECTOR,
            )
            account_data = await self._read_logged_in_account(session, account.email)
            if account_data is not None:
                if not session.is_closed and on_account_data is not None:
                    on_account_data(account_data)
            else:
                login_ok = await self._perform_login(session, account.email, password)
                if login_ok:
                    account_data = await self._read_logged_in_account(
                        session, account.email
                    )
                    if (
                        account_data is not None
                        and not session.is_closed
                        and on_account_data is not None
                    ):
                        on_account_data(account_data)
                elif not session.is_closed and on_login_failed is not None:
                    on_login_failed(account.email)
            await session.wait_until_closed()
            return account_data
