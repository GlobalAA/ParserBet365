import argparse
import asyncio
import sys
from collections.abc import Callable, Coroutine
from contextlib import suppress
from getpass import getpass
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from bet365.application.add_account import AddAccount
from bet365.application.open_account_browser import OpenAccountBrowser
from bet365.domain.account import AccountAlreadyExistsError, NoAccountsError
from bet365.domain.proxy import InvalidProxyError, ProxyConfig, parse_proxy
from bet365.infrastructure.browser import BrowserLaunchError, PatchrightBrowser
from bet365.infrastructure.cipher import CipherError, FernetCipher
from bet365.infrastructure.config import Settings
from bet365.infrastructure.db.repository import SqlAlchemyAccountRepository
from bet365.infrastructure.db.session import session_factory


def _require_settings() -> Settings:
    try:
        return Settings()  # pyright: ignore[reportCallIssue]
    except ValidationError as error:
        fields = ", ".join(
            f"BET365_{str(item['loc'][0]).upper()}"
            for item in error.errors()
            if item.get("loc")
        )
        target = fields or "налаштування"
        sys.exit(f"Помилка конфігурації у .env: перевірте {target}")


def _require_cipher(settings: Settings) -> FernetCipher:
    try:
        return FernetCipher(settings.encryption_key.get_secret_value())
    except CipherError as error:
        sys.exit(f"{error}. Перевірте BET365_ENCRYPTION_KEY у .env")


def _run_db_action(
    settings: Settings,
    action: Callable[[SqlAlchemyAccountRepository], Coroutine[object, object, None]],
) -> None:
    async def _runner() -> None:
        database_url = settings.database_url.get_secret_value()
        async with session_factory(database_url) as factory:
            await action(SqlAlchemyAccountRepository(factory))

    try:
        asyncio.run(_runner())
    except SQLAlchemyError as error:
        detail = getattr(error, "orig", error)
        sys.exit(f"Помилка бази даних: {detail}")
    except OSError as error:
        sys.exit(f"Системна помилка з'єднання або файлової системи: {error}")


def run_browser() -> None:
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
            lambda repository: OpenAccountBrowser(repository, browser, cipher).execute(
                start_url=settings.start_url,
            ),
        )
    except NoAccountsError:
        sys.exit(
            "У базі немає акаунтів. Додайте: uv run bet365 add-account <email> <profile_path> [--proxy <proxy>]"
        )
    except (CipherError, InvalidProxyError) as error:
        sys.exit(f"Помилка конфігурації проксі акаунта: {error}")
    except BrowserLaunchError as error:
        sys.exit(f"Помилка запуску браузера: {error}")


def add_account(
    email: str,
    profile_path: str,
    proxy: str | None = None,
) -> None:
    email = email.strip().lower()
    if "@" not in email:
        sys.exit("Некоректний email")

    profile_dir = Path(profile_path).expanduser().resolve()
    if not profile_dir.is_dir():
        sys.exit(f"Папку профілю не знайдено: {profile_dir}")
    resolved_profile = str(profile_dir)

    parsed_proxy: ProxyConfig | None = None
    if proxy is not None:
        try:
            parsed_proxy = parse_proxy(proxy)
        except InvalidProxyError as error:
            sys.exit(str(error))

    settings = _require_settings()
    cipher = _require_cipher(settings)

    password = getpass("Пароль: ")
    if not password:
        sys.exit("Пароль не може бути порожнім")

    proxy_label = parsed_proxy.masked_url() if parsed_proxy else "(не вказано)"
    print(
        f"\nEmail:   {email}\n"
        f"Профіль: {resolved_profile}\n"
        f"Проксі:  {proxy_label}\n"
        "Пароль:  ********\n"
    )
    if input("Додати акаунт? [y/N] ").strip().lower() != "y":
        print("Скасовано")
        return

    try:
        _run_db_action(
            settings,
            lambda repository: AddAccount(repository, cipher).execute(
                email,
                password,
                resolved_profile,
                proxy=proxy,
            ),
        )
    except AccountAlreadyExistsError:
        sys.exit(f"Акаунт {email} уже є в базі")
    print("Акаунт додано")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="bet365")
    commands = parser.add_subparsers(dest="command")
    add = commands.add_parser("add-account", help="додати акаунт у базу")
    add.add_argument("email")
    add.add_argument("profile_path", help="шлях до папки профілю Chrome")
    add.add_argument(
        "--proxy",
        default=None,
        help="проксі у форматі [scheme://][user:pass@]host:port (необов'язково)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    with suppress(KeyboardInterrupt):
        if args.command == "add-account":
            add_account(args.email, args.profile_path, args.proxy)
        else:
            run_browser()
