from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Protocol

from bet365.domain.bet_signal import PartnerStreamEvent
from bet365.domain.partner_api import PartnerSettings
from bet365.domain.proxy import ProxyConfig

DEFAULT_ACTION_TIMEOUT_MS = 5_000
DEFAULT_CLICK_DELAY_SECONDS: tuple[float, float] = (1.5, 2.0)
DEFAULT_TYPE_DELAY_MS: tuple[float, float] = (90.0, 150.0)


class BrowserOperationError(Exception):
    pass


class ElementNotFoundError(BrowserOperationError):
    pass


class BrowserSession(Protocol):
    @property
    def is_closed(self) -> bool: ...

    async def open_page(self, url: str) -> None: ...

    async def click(
        self,
        selector: str,
        *,
        index: int = 0,
        container_selector: str | None = None,
        container_index: int = 0,
        has_child_selector: str | None = None,
        has_child_exact_text: str | None = None,
        has_non_empty_text: bool = False,
        timeout_ms: int = DEFAULT_ACTION_TIMEOUT_MS,
        delay_before_click: tuple[float, float] | None = DEFAULT_CLICK_DELAY_SECONDS,
    ) -> None: ...

    async def click_if_visible(
        self,
        selector: str,
        *,
        index: int = 0,
        container_selector: str | None = None,
        container_index: int = 0,
        has_child_selector: str | None = None,
        has_child_exact_text: str | None = None,
        has_non_empty_text: bool = False,
        timeout_ms: int = DEFAULT_ACTION_TIMEOUT_MS,
        delay_before_click: tuple[float, float] | None = DEFAULT_CLICK_DELAY_SECONDS,
    ) -> bool: ...

    async def type_text(
        self,
        selector: str,
        text: str,
        *,
        index: int = 0,
        container_selector: str | None = None,
        container_index: int = 0,
        timeout_ms: int = DEFAULT_ACTION_TIMEOUT_MS,
        delay_range_ms: tuple[float, float] = DEFAULT_TYPE_DELAY_MS,
        delay_before_click: tuple[float, float] | None = DEFAULT_CLICK_DELAY_SECONDS,
        clear_first: bool = False,
        press_enter: bool = False,
    ) -> None: ...

    async def is_visible(
        self,
        selector: str,
        *,
        index: int = 0,
        container_selector: str | None = None,
        container_index: int = 0,
        timeout_ms: int = DEFAULT_ACTION_TIMEOUT_MS,
    ) -> bool: ...

    async def count(
        self,
        selector: str,
        *,
        container_selector: str | None = None,
        container_index: int = 0,
    ) -> int: ...

    async def get_text(
        self,
        selector: str,
        *,
        index: int = 0,
        container_selector: str | None = None,
        container_index: int = 0,
        timeout_ms: int = DEFAULT_ACTION_TIMEOUT_MS,
    ) -> str | None: ...

    async def has_pseudo_element(
        self,
        selector: str,
        pseudo_element: str = "::after",
        *,
        index: int = 0,
        container_selector: str | None = None,
        container_index: int = 0,
        has_child_selector: str | None = None,
        has_child_exact_text: str | None = None,
        timeout_ms: int = DEFAULT_ACTION_TIMEOUT_MS,
    ) -> bool | None: ...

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


class PartnerApiClient(Protocol):
    async def get_settings(self, api_token: str) -> PartnerSettings: ...


class PartnerSignalStream(Protocol):
    def stream_bets(
        self,
        api_token: str,
        systems: tuple[int, ...] = (),
    ) -> AsyncIterator[PartnerStreamEvent]: ...


class Notifier(Protocol):
    async def notify(self, message: str) -> None: ...
