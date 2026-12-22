import asyncio
from collections.abc import Callable, Coroutine
from contextlib import suppress
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from loguru import logger
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from bet365.application.add_account import AddAccount
from bet365.application.open_account_browser import OpenAccountBrowser
from bet365.application.ports import BrowserOperationError
from bet365.application.simulate_bet import SimulateBet
from bet365.application.test_account_proxy import TestAccountProxy
from bet365.domain.account import (
    AccountAlreadyExistsError,
    AccountApiTokenNotConfiguredError,
    AccountNotFoundError,
    AccountProxyNotConfiguredError,
    NoAccountsError,
)
from bet365.domain.bet_signal import BetSignalStorageError
from bet365.domain.partner_api import PartnerApiError, PartnerSettings
from bet365.domain.proxy import InvalidProxyError, ProxyConfig, parse_proxy
from bet365.infrastructure.browser import BrowserLaunchError, PatchrightBrowser
from bet365.infrastructure.cipher import CipherError, FernetCipher
from bet365.infrastructure.config import Settings
from bet365.infrastructure.db.bet_signal_repository import (
    SqlAlchemyBetSignalRepository,
)
from bet365.infrastructure.db.repository import SqlAlchemyAccountRepository
from bet365.infrastructure.db.session import SessionFactory, session_factory
from bet365.infrastructure.logging import configure_logging
from bet365.infrastructure.partner_api import AiohttpPartnerApiClient
from bet365.infrastructure.partner_ws import AiohttpPartnerSignalStream
from bet365.infrastructure.telegram import create_telegram_notifier

app = typer.Typer(add_completion=False)


def _fail(message: str) -> NoReturn:
    logger.error("{}", message)
    raise typer.Exit(code=1)


def _require_settings() -> Settings:
    try:
        settings = Settings()  # pyright: ignore[reportCallIssue]
    except ValidationError as error:
        fields = ", ".join(
            f"BET365_{str(item['loc'][0]).upper()}"
            for item in error.errors()
            if item.get("loc")
        )
        target = fields or "налаштування"
        _fail(f"Помилка конфігурації у .env: перевірте {target}")
    configure_logging(settings.log_level)
    return settings


def _require_cipher(settings: Settings) -> FernetCipher:
    try:
        return FernetCipher(settings.encryption_key.get_secret_value())
    except CipherError as error:
        _fail(f"{error}. Перевірте BET365_ENCRYPTION_KEY у .env")


def _run_db_action(
    settings: Settings,
    action: Callable[[SessionFactory], Coroutine[object, object, object]],
) -> None:
    async def _runner() -> None:
        database_url = settings.database_url.get_secret_value()
        async with session_factory(database_url) as factory:
            await action(factory)

    try:
        asyncio.run(_runner())
    except (SQLAlchemyError, BetSignalStorageError) as error:
        detail = getattr(error, "orig", error)
        _fail(f"Помилка бази даних: {detail}")
    except OSError as error:
        _fail(f"Системна помилка з'єднання або файлової системи: {error}")


def _run_browser_action(
    action: Callable[
        [
            SessionFactory,
            PatchrightBrowser,
            FernetCipher,
            Settings,
        ],
        Coroutine[object, object, object],
    ],
) -> None:
    settings = _require_settings()
    cipher = _require_cipher(settings)
    browser = PatchrightBrowser(
        chrome_path=settings.chrome_path,
        cdp_port_start=settings.cdp_port_start,
        connect_delay_seconds=settings.cdp_connect_delay_seconds,
    )
    try:
        _run_db_action(
            settings,
            lambda factory: action(factory, browser, cipher, settings),
        )
    except CipherError as error:
        _fail(f"Помилка розшифрування даних акаунта: {error}")
    except InvalidProxyError as error:
        _fail(f"Помилка конфігурації проксі акаунта: {error}")
    except BrowserLaunchError as error:
        _fail(f"Помилка запуску браузера: {error}")
    except BrowserOperationError as error:
        _fail(f"Помилка роботи з браузером: {error}")


def _prompt_partner_token(settings: Settings) -> tuple[str, PartnerSettings]:
    client = AiohttpPartnerApiClient(base_url=settings.partner_api_url)
    while True:
        api_token = typer.prompt("API токен", hide_input=True).strip()
        if not api_token:
            logger.warning("API токен не може бути порожнім")
            continue

        try:
            partner_settings = asyncio.run(client.get_settings(api_token))
        except PartnerApiError as error:
            code_suffix = f" ({error.code})" if error.code else ""
            logger.error(
                "Помилка отримання налаштувань API{}: {}",
                code_suffix,
                error.message,
            )
            continue

        if not partner_settings.websocket_enabled:
            logger.warning(
                "У цього токена немає доступу до WebSocket. Введіть інший токен із підтримкою WebSocket"
            )
            continue

        return api_token, partner_settings


def _run_browser() -> None:
    async def _action(
        factory: SessionFactory,
        browser: PatchrightBrowser,
        cipher: FernetCipher,
        settings: Settings,
    ) -> None:
        async with create_telegram_notifier(settings) as notifier:
            await OpenAccountBrowser(
                SqlAlchemyAccountRepository(factory),
                SqlAlchemyBetSignalRepository(factory),
                browser,
                cipher,
                AiohttpPartnerSignalStream(base_url=settings.partner_ws_url),
                notifier=notifier,
            ).execute(
                start_url=settings.start_url,
                stake_amount=settings.stake_amount,
                max_signal_age_seconds=settings.signal_max_age_seconds,
            )

    try:
        _run_browser_action(_action)
    except NoAccountsError:
        _fail(
            "У базі немає акаунтів. Додайте: uv run bet365 add-account <email> <profile_path> [--proxy <proxy>]"
        )
    except AccountApiTokenNotConfiguredError as error:
        _fail(f"Для акаунта {error} не налаштовано API токен")


@app.command(
    "test-bet", help="симулювати відкриття матчу та введення ставки без WebSocket"
)
def test_bet(
    url: Annotated[str, typer.Argument(help="посилання на матч Bet365")],
    bet_name: Annotated[
        str,
        typer.Argument(help="назва вибору (команди) для пошуку у маркеті 1777"),
    ],
) -> None:
    async def _action(
        factory: SessionFactory,
        browser: PatchrightBrowser,
        cipher: FernetCipher,
        settings: Settings,
    ) -> None:
        async with create_telegram_notifier(settings) as notifier:
            await SimulateBet(
                SqlAlchemyAccountRepository(factory),
                browser,
                cipher,
                notifier=notifier,
            ).execute(
                start_url=settings.start_url,
                bet_url=url,
                bet_name=bet_name,
                stake_amount=settings.stake_amount,
            )

    try:
        _run_browser_action(_action)
    except NoAccountsError:
        _fail(
            "У базі немає акаунтів. Додайте: uv run bet365 add-account <email> <profile_path> [--proxy <proxy>]"
        )


@app.command("test-proxy", help="перевірити проксі акаунта на 2ip.io")
def test_proxy(
    account_id: Annotated[int, typer.Argument(min=1, help="ID акаунта в базі даних")],
) -> None:
    try:
        _run_browser_action(
            lambda factory, browser, cipher, _: TestAccountProxy(
                SqlAlchemyAccountRepository(factory), browser, cipher
            ).execute(account_id)
        )
    except AccountNotFoundError:
        _fail(f"Акаунт з ID {account_id} не знайдено в базі")
    except AccountProxyNotConfiguredError as error:
        _fail(f"Для акаунта #{account_id} ({error}) проксі не налаштовано")


@app.command("add-account", help="додати акаунт у базу")
def add_account(
    email: Annotated[str, typer.Argument(help="email акаунта")],
    profile_path: Annotated[Path, typer.Argument(help="шлях до папки профілю Chrome")],
    proxy: Annotated[
        str | None,
        typer.Option(
            "--proxy",
            help="проксі у форматі [scheme://][user:pass@]host:port або [scheme://]host:port:user:pass",
        ),
    ] = None,
) -> None:
    email = email.strip()
    if "@" not in email:
        _fail("Некоректний email")

    profile_dir = profile_path.expanduser().resolve()
    if not profile_dir.is_dir():
        _fail(f"Папку профілю не знайдено: {profile_dir}")
    resolved_profile = str(profile_dir)

    parsed_proxy: ProxyConfig | None = None
    if proxy is not None:
        try:
            parsed_proxy = parse_proxy(proxy)
        except InvalidProxyError as error:
            _fail(str(error))

    settings = _require_settings()
    cipher = _require_cipher(settings)

    password = typer.prompt("Пароль", hide_input=True)
    if not password:
        _fail("Пароль не може бути порожнім")

    api_token, partner_settings = _prompt_partner_token(settings)
    system_ids = tuple(system.id for system in partner_settings.systems)

    proxy_label = parsed_proxy.masked_url() if parsed_proxy else "(не вказано)"
    systems_label = (
        ", ".join(f"{system.id} ({system.name})" for system in partner_settings.systems)
        or "(немає)"
    )
    typer.echo(
        f"\nEmail:   {email}\n"
        f"Профіль: {resolved_profile}\n"
        f"Проксі:  {proxy_label}\n"
        f"Домен:   {partner_settings.domain}\n"
        f"Системи: {systems_label}\n"
        "Токен:   ********\n"
        "Пароль:  ********\n"
    )
    if not typer.confirm("Додати акаунт?", default=False):
        logger.info("Додавання акаунта скасовано")
        return

    try:
        _run_db_action(
            settings,
            lambda factory: AddAccount(
                SqlAlchemyAccountRepository(factory), cipher
            ).execute(
                email,
                password,
                resolved_profile,
                api_token=api_token,
                domain=partner_settings.domain,
                proxy=parsed_proxy,
                systems=system_ids,
            ),
        )
    except AccountAlreadyExistsError:
        _fail(f"Акаунт {email} уже є в базі")
    logger.info("Акаунт {} додано", email)


@app.callback(invoke_without_command=True)
def _default(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        _run_browser()


def main() -> None:
    configure_logging()
    with suppress(KeyboardInterrupt):
        app()
