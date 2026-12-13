from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Protocol

from bet365.domain.proxy import ProxyConfig

DEFAULT_TYPE_DELAY_MS: tuple[float, float] = (5.0, 15.0)


class BrowserSession(Protocol):
    async def open_page(self, url: str) -> None: ...

    async def click(
        self,
        selector: str,
        timeout_ms: int = 10_000,
        delay_before_click: tuple[float, float] | None = None,
    ) -> None: ...

    async def click_if_visible(
        self,
        container_selector: str,
        target_selector: str,
        timeout_ms: int = 10_000,
        delay_before_click: tuple[float, float] | None = None,
    ) -> bool: ...

    async def type_text(
        self,
        selector: str,
        text: str,
        timeout_ms: int = 10_000,
        delay_range_ms: tuple[float, float] = DEFAULT_TYPE_DELAY_MS,
        clear_first: bool = False,
    ) -> None: ...

    async def wait_until_closed(self) -> None: ...


class BrowserLauncher(Protocol):
    def launch(
        self,
        user_data_dir: Path,
        proxy: ProxyConfig | None = None,
    ) -> AbstractAsyncContextManager[BrowserSession]: ...


class SecretCipher(Protocol):
    def encrypt(self, value: str) -> str: ...

    def decrypt(self, encrypted_value: str) -> str: ...
