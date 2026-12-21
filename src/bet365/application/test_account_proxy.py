from pathlib import Path

from loguru import logger

from bet365.application.ports import BrowserLauncher, SecretCipher
from bet365.domain.account import (
    AccountNotFoundError,
    AccountProxyNotConfiguredError,
    AccountRepository,
)
from bet365.domain.proxy import parse_proxy

PROXY_CHECK_URL = "https://2ip.io"


class TestAccountProxy:
    def __init__(
        self,
        repository: AccountRepository,
        browser: BrowserLauncher,
        cipher: SecretCipher,
    ) -> None:
        self._repository = repository
        self._browser = browser
        self._cipher = cipher

    async def execute(self, account_id: int) -> None:
        account = await self._repository.get_by_id(account_id)
        if account is None:
            raise AccountNotFoundError(account_id)
        if not account.encrypted_proxy:
            raise AccountProxyNotConfiguredError(account.email)

        profile_dir = Path(account.profile_path)
        proxy = parse_proxy(self._cipher.decrypt(account.encrypted_proxy))
        logger.info(
            "Перевірка проксі {} для акаунта {} на {}",
            proxy.masked_url(),
            account.email,
            PROXY_CHECK_URL,
        )

        async with self._browser.launch(profile_dir, proxy=proxy) as session:
            await session.open_page(PROXY_CHECK_URL)
            await session.wait_until_closed()
