import asyncio
import random
from pathlib import Path

from bet365.application.ports import BrowserLauncher, SecretCipher
from bet365.domain.account import AccountRepository, NoAccountsError
from bet365.domain.proxy import parse_proxy

GOOGLE_HOME_URL = "https://www.google.com"
GOOGLE_SEARCH_URL = "https://www.google.com/search?q=bet365"
STEP_DELAY_RANGE_SECONDS = (1.0, 2.0)
COOKIE_BANNER_SELECTOR = "div.rcc-f"
COOKIE_ACCEPT_BUTTON_SELECTOR = "button.rcc-4"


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

    async def execute(self, start_url: str) -> None:
        account = await self._repository.get_first()
        if account is None:
            raise NoAccountsError

        profile_dir = Path(account.profile_path)
        proxy = (
            parse_proxy(self._cipher.decrypt(account.encrypted_proxy))
            if account.encrypted_proxy
            else None
        )
        navigation_steps = (GOOGLE_HOME_URL, GOOGLE_SEARCH_URL, start_url)

        async with self._browser.launch(profile_dir, proxy=proxy) as session:
            for index, url in enumerate(navigation_steps):
                await session.open_page(url)
                if index < len(navigation_steps) - 1:
                    await asyncio.sleep(random.uniform(*STEP_DELAY_RANGE_SECONDS))
            await session.click_if_visible(
                COOKIE_BANNER_SELECTOR,
                COOKIE_ACCEPT_BUTTON_SELECTOR,
                delay_before_click=STEP_DELAY_RANGE_SECONDS,
            )
            await session.wait_until_closed()
