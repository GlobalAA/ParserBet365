import asyncio
import itertools
import json
import os
import random
import re
import shutil
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from loguru import logger
from patchright.async_api import (
    Browser,
    BrowserContext,
    Locator,
    Page,
    async_playwright,
)
from patchright.async_api import Error as PlaywrightError
from patchright.async_api import TimeoutError as PlaywrightTimeoutError

from bet365.application.ports import (
    DEFAULT_ACTION_TIMEOUT_MS,
    DEFAULT_CLICK_DELAY_SECONDS,
    DEFAULT_TYPE_DELAY_MS,
    BrowserOperationError,
    ElementNotFoundError,
)
from bet365.domain.proxy import ProxyConfig
from bet365.infrastructure.browser_actions import (
    ElementBoundsError,
    click_locator,
    type_into_locator,
)
from bet365.infrastructure.socks5_bridge import Socks5BridgeError, socks5_bridge


class BrowserLaunchError(Exception):
    pass


_NON_EMPTY_TEXT_PATTERN = re.compile(r"\S")

_PROFILE_DISABLED_PREFS: dict[str, bool] = {
    "password_manager_enabled": False,
    "password_manager_leak_detection": False,
}


def _ensure_chrome_preferences(user_data_dir: Path) -> None:
    prefs_path = user_data_dir / "Default" / "Preferences"
    try:
        prefs_path.parent.mkdir(parents=True, exist_ok=True)
        if prefs_path.exists():
            raw = prefs_path.read_text(encoding="utf-8")
            parsed: object = json.loads(raw) if raw.strip() else {}
            if not isinstance(parsed, dict):
                raise BrowserLaunchError(
                    f"Некоректний формат файлу налаштувань Chrome: {prefs_path}"
                )
            prefs: dict[str, Any] = parsed
            changed = False
        else:
            prefs = {}
            changed = True

        if prefs.get("credentials_enable_service") is not False:
            prefs["credentials_enable_service"] = False
            changed = True

        profile = prefs.get("profile")
        if not isinstance(profile, dict):
            profile = {}
            prefs["profile"] = profile
            changed = True

        for key, expected in _PROFILE_DISABLED_PREFS.items():
            if profile.get(key) is not expected:
                profile[key] = expected
                changed = True

        if changed:
            prefs_path.write_text(
                json.dumps(prefs, ensure_ascii=False),
                encoding="utf-8",
            )
    except (OSError, ValueError) as error:
        raise BrowserLaunchError(
            f"Не вдалося оновити налаштування Chrome ({prefs_path}): {error}"
        ) from error


def _find_chrome_executable(configured_path: Path | None) -> Path:
    if configured_path is not None:
        if configured_path.is_file():
            return configured_path
        raise BrowserLaunchError(f"Chrome не знайдено за шляхом: {configured_path}")

    candidates: list[Path] = []
    if sys.platform == "win32":
        for env_var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env_var)
            if base:
                candidates.append(
                    Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"
                )
        for binary in ("chrome.exe", "chrome"):
            found = shutil.which(binary)
            if found:
                candidates.append(Path(found))
    elif sys.platform == "darwin":
        candidates.append(
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        )
    else:
        for binary in ("google-chrome", "google-chrome-stable", "chromium"):
            found = shutil.which(binary)
            if found:
                candidates.append(Path(found))

    for candidate in candidates:
        if candidate.is_file():
            return candidate

    raise BrowserLaunchError(
        "Не вдалося знайти Google Chrome. Вкажіть BET365_CHROME_PATH у .env"
    )


async def _stop_process(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    with suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), timeout=2)
    if process.returncode is None:
        process.terminate()
        with suppress(TimeoutError):
            await asyncio.wait_for(process.wait(), timeout=3)
    if process.returncode is None:
        process.kill()


@asynccontextmanager
async def _prepare_proxy(
    proxy: ProxyConfig | None,
) -> AsyncGenerator[ProxyConfig | None]:
    if proxy is None:
        yield None
        return

    if proxy.has_auth and proxy.scheme == "socks4":
        raise BrowserLaunchError(
            "Авторизація для SOCKS4-проксі не підтримується. "
            "Використовуйте SOCKS5 або HTTP проксі"
        )

    if proxy.has_auth and proxy.scheme == "socks5":
        try:
            async with socks5_bridge(proxy) as local_proxy:
                yield local_proxy
        except (OSError, Socks5BridgeError) as error:
            raise BrowserLaunchError(
                f"Не вдалося запустити локальний SOCKS5-міст: {error}"
            ) from error
        return

    yield proxy


class PatchrightSession:
    def __init__(
        self,
        browser: Browser,
        proxy: ProxyConfig | None = None,
    ) -> None:
        self._browser = browser
        self._proxy = proxy
        self._closed = asyncio.Event()
        self._auth_pages: set[Page] = set()
        self._auth_contexts: set[BrowserContext] = set()
        self._background_tasks: set[asyncio.Task[None]] = set()
        browser.on("disconnected", lambda _: self._closed.set())

    @property
    def is_closed(self) -> bool:
        return self._closed.is_set()

    def _on_task_done(self, task: asyncio.Task[None]) -> None:
        self._background_tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None and not self._closed.is_set():
            logger.debug("Фонова CDP-операція завершилася з помилкою: {}", error)

    def _spawn(self, coro: Coroutine[object, object, None]) -> None:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._on_task_done)

    async def _ensure_proxy_auth(self, page: Page) -> None:
        if self._proxy is None or not self._proxy.has_auth or page in self._auth_pages:
            return

        self._auth_pages.add(page)
        proxy = self._proxy
        cdp = await page.context.new_cdp_session(page)

        async def _continue_request(params: dict[str, Any]) -> None:
            with suppress(PlaywrightError):
                await cdp.send(
                    "Fetch.continueRequest",
                    {"requestId": params["requestId"]},
                )

        async def _continue_auth(params: dict[str, Any]) -> None:
            challenge = params.get("authChallenge") or {}
            # Передаємо облікові дані лише самому проксі, щоб не розкривати їх сайтам
            if challenge.get("source") == "Proxy":
                auth_response: dict[str, str] = {
                    "response": "ProvideCredentials",
                    "username": proxy.username or "",
                    "password": proxy.password or "",
                }
            else:
                auth_response = {"response": "Default"}

            with suppress(PlaywrightError):
                await cdp.send(
                    "Fetch.continueWithAuth",
                    {
                        "requestId": params["requestId"],
                        "authChallengeResponse": auth_response,
                    },
                )

        cdp.on(
            "Fetch.requestPaused",
            lambda params: self._spawn(_continue_request(params)),
        )
        cdp.on(
            "Fetch.authRequired",
            lambda params: self._spawn(_continue_auth(params)),
        )
        await cdp.send(
            "Fetch.enable",
            {
                "patterns": [{"urlPattern": "*", "requestStage": "Request"}],
                "handleAuthRequests": True,
            },
        )

    async def _active_page(self) -> Page:
        context = (
            self._browser.contexts[0]
            if self._browser.contexts
            else await self._browser.new_context()
        )
        if (
            self._proxy is not None
            and self._proxy.has_auth
            and context not in self._auth_contexts
        ):
            self._auth_contexts.add(context)
            context.on(
                "page",
                lambda new_page: self._spawn(self._ensure_proxy_auth(new_page)),
            )
        page = context.pages[0] if context.pages else await context.new_page()
        await self._ensure_proxy_auth(page)
        return page

    async def _with_page[T](
        self,
        operation: Callable[[Page], Awaitable[T]],
        *,
        default: T,
    ) -> T:
        if self._closed.is_set():
            return default
        try:
            page = await self._active_page()
            return await operation(page)
        except PlaywrightError as error:
            if self._closed.is_set():
                return default
            raise BrowserOperationError(str(error)) from error

    def _resolve_root(
        self,
        page: Page,
        container_selector: str | None = None,
        container_index: int = 0,
    ) -> Page | Locator:
        return (
            page.locator(container_selector).nth(container_index)
            if container_selector is not None
            else page
        )

    def _resolve_locator(
        self,
        page: Page,
        selector: str,
        *,
        index: int = 0,
        container_selector: str | None = None,
        container_index: int = 0,
        has_child_selector: str | None = None,
        has_child_exact_text: str | None = None,
        has_non_empty_text: bool = False,
    ) -> Locator:
        root = self._resolve_root(page, container_selector, container_index)
        locator = root.locator(selector)
        exact_pattern = (
            re.compile(rf"^\s*{re.escape(has_child_exact_text)}\s*$")
            if has_child_exact_text is not None
            else None
        )
        if has_child_selector is not None:
            child = page.locator(has_child_selector)
            if exact_pattern is not None:
                child = child.filter(has_text=exact_pattern)
            locator = locator.filter(has=child)
        elif exact_pattern is not None:
            locator = locator.filter(has_text=exact_pattern)
        if has_non_empty_text:
            locator = locator.filter(has_text=_NON_EMPTY_TEXT_PATTERN)
        return locator.nth(index)

    async def _prepare_target(
        self,
        page: Page,
        selector: str,
        *,
        index: int,
        container_selector: str | None,
        container_index: int,
        timeout_ms: int,
        delay_before_click: tuple[float, float] | None,
        has_child_selector: str | None = None,
        has_child_exact_text: str | None = None,
        has_non_empty_text: bool = False,
    ) -> Locator | None:
        target = self._resolve_locator(
            page,
            selector,
            index=index,
            container_selector=container_selector,
            container_index=container_index,
            has_child_selector=has_child_selector,
            has_child_exact_text=has_child_exact_text,
            has_non_empty_text=has_non_empty_text,
        )
        try:
            await target.wait_for(state="visible", timeout=timeout_ms)
        except PlaywrightTimeoutError as error:
            raise ElementNotFoundError(f"Елемент не знайдено: {selector}") from error

        if delay_before_click is not None:
            await asyncio.sleep(random.uniform(*delay_before_click))
            if self._closed.is_set():
                return None

        return target

    async def open_page(self, url: str) -> None:
        async def _action(page: Page) -> None:
            await page.goto(url, wait_until="domcontentloaded")

        await self._with_page(_action, default=None)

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
    ) -> None:
        async def _action(page: Page) -> None:
            target = await self._prepare_target(
                page,
                selector,
                index=index,
                container_selector=container_selector,
                container_index=container_index,
                has_child_selector=has_child_selector,
                has_child_exact_text=has_child_exact_text,
                has_non_empty_text=has_non_empty_text,
                timeout_ms=timeout_ms,
                delay_before_click=delay_before_click,
            )
            if target is None:
                return
            try:
                await click_locator(target)
            except ElementBoundsError as error:
                raise ElementNotFoundError(
                    f"Елемент не знайдено: {selector}"
                ) from error

        await self._with_page(_action, default=None)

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
    ) -> bool:
        if self._closed.is_set():
            return False
        try:
            await self.click(
                selector,
                index=index,
                container_selector=container_selector,
                container_index=container_index,
                has_child_selector=has_child_selector,
                has_child_exact_text=has_child_exact_text,
                has_non_empty_text=has_non_empty_text,
                timeout_ms=timeout_ms,
                delay_before_click=delay_before_click,
            )
        except ElementNotFoundError:
            return False
        return not self._closed.is_set()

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
    ) -> None:
        async def _action(page: Page) -> None:
            target = await self._prepare_target(
                page,
                selector,
                index=index,
                container_selector=container_selector,
                container_index=container_index,
                timeout_ms=timeout_ms,
                delay_before_click=delay_before_click,
            )
            if target is None:
                return
            try:
                await type_into_locator(
                    target,
                    text,
                    delay_range_ms=delay_range_ms,
                    clear_first=clear_first,
                    press_enter=press_enter,
                )
            except ElementBoundsError as error:
                raise ElementNotFoundError(
                    f"Елемент не знайдено: {selector}"
                ) from error

        await self._with_page(_action, default=None)

    async def is_visible(
        self,
        selector: str,
        *,
        index: int = 0,
        container_selector: str | None = None,
        container_index: int = 0,
        timeout_ms: int = DEFAULT_ACTION_TIMEOUT_MS,
    ) -> bool:
        async def _action(page: Page) -> bool:
            target = self._resolve_locator(
                page,
                selector,
                index=index,
                container_selector=container_selector,
                container_index=container_index,
            )
            try:
                await target.wait_for(state="visible", timeout=timeout_ms)
            except PlaywrightTimeoutError:
                return False
            return True

        return await self._with_page(_action, default=False)

    async def count(
        self,
        selector: str,
        *,
        container_selector: str | None = None,
        container_index: int = 0,
    ) -> int:
        async def _action(page: Page) -> int:
            root = self._resolve_root(page, container_selector, container_index)
            return await root.locator(selector).count()

        return await self._with_page(_action, default=0)

    async def get_text(
        self,
        selector: str,
        *,
        index: int = 0,
        container_selector: str | None = None,
        container_index: int = 0,
        timeout_ms: int = DEFAULT_ACTION_TIMEOUT_MS,
    ) -> str | None:
        async def _action(page: Page) -> str | None:
            target = self._resolve_locator(
                page,
                selector,
                index=index,
                container_selector=container_selector,
                container_index=container_index,
            )
            try:
                await target.wait_for(state="visible", timeout=timeout_ms)
                return await target.inner_text()
            except PlaywrightTimeoutError:
                return None

        return await self._with_page(_action, default=None)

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
    ) -> bool | None:
        async def _action(page: Page) -> bool | None:
            target = self._resolve_locator(
                page,
                selector,
                index=index,
                container_selector=container_selector,
                container_index=container_index,
                has_child_selector=has_child_selector,
                has_child_exact_text=has_child_exact_text,
            )
            try:
                await target.wait_for(state="visible", timeout=timeout_ms)
            except PlaywrightTimeoutError:
                return None
            # Псевдоелементи не існують у DOM-дереві, тому їх наявність перевіряється через getComputedStyle
            return bool(
                await target.evaluate(
                    """(el, pseudo) => {
                        const style = window.getComputedStyle(el, pseudo);
                        return (
                            style.content !== 'none' &&
                            style.content !== 'normal' &&
                            style.display !== 'none' &&
                            style.visibility !== 'hidden'
                        );
                    }""",
                    pseudo_element,
                )
            )

        return await self._with_page(_action, default=None)

    async def wait_until_closed(self) -> None:
        await self._closed.wait()


class PatchrightBrowser:
    def __init__(
        self,
        chrome_path: Path | None = None,
        cdp_port_start: int = 9000,
        connect_delay_seconds: float = 5.0,
    ) -> None:
        self._chrome_path = chrome_path
        self._ports = itertools.count(cdp_port_start)
        self._connect_delay_seconds = connect_delay_seconds

    @asynccontextmanager
    async def launch(
        self,
        user_data_dir: Path,
        proxy: ProxyConfig | None = None,
    ) -> AsyncGenerator[PatchrightSession]:
        resolved_dir = user_data_dir.expanduser().resolve()
        if not resolved_dir.is_dir():
            raise BrowserLaunchError(f"Папку профілю не знайдено: {resolved_dir}")

        _ensure_chrome_preferences(resolved_dir)
        executable = _find_chrome_executable(self._chrome_path)
        port = next(self._ports)

        async with _prepare_proxy(proxy) as effective_proxy:
            args = [
                str(executable),
                f"--remote-debugging-port={port}",
                f"--user-data-dir={resolved_dir}",
                "--disable-features=PasswordLeakDetection",
            ]
            if effective_proxy is not None:
                args.append(f"--proxy-server={effective_proxy.server}")
                if effective_proxy.scheme == "socks5":
                    excludes = " , ".join(
                        f"EXCLUDE {host}"
                        for host in dict.fromkeys(
                            ("127.0.0.1", "localhost", effective_proxy.host)
                        )
                    )
                    args.append(f"--host-resolver-rules=MAP * ~NOTFOUND , {excludes}")

            logger.debug(
                "Запуск Chrome на CDP-порту {} (профіль: {})",
                port,
                resolved_dir,
            )
            process = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.sleep(self._connect_delay_seconds)
                if process.returncode is not None:
                    raise BrowserLaunchError(
                        "Chrome завершився до підключення через CDP"
                    )

                async with async_playwright() as playwright:
                    try:
                        browser = await playwright.chromium.connect_over_cdp(
                            f"http://127.0.0.1:{port}"
                        )
                    except (PlaywrightError, OSError) as error:
                        raise BrowserLaunchError(
                            f"Не вдалося підключитися до Chrome через CDP (порт {port}): {error}"
                        ) from error

                    logger.debug("Підключено до Chrome через CDP (порт {})", port)
                    try:
                        yield PatchrightSession(browser, proxy=effective_proxy)
                    finally:
                        with suppress(PlaywrightError, OSError):
                            await browser.close()
            finally:
                await _stop_process(process)
                logger.debug("Процес Chrome зупинено (порт {})", port)
