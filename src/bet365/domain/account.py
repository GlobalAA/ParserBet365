from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit


@dataclass(frozen=True)
class Account:
    email: str
    encrypted_password: str
    profile_path: str
    encrypted_proxy: str | None = None
    encrypted_api_token: str | None = None
    domain: str | None = None
    systems: tuple[int, ...] = ()
    id: int | None = None


def apply_bet365_domain(url: str, domain: str | None) -> str:
    if not domain:
        return url

    normalized_domain = domain.strip().lower()
    if not normalized_domain:
        return url
    if not normalized_domain.startswith("."):
        normalized_domain = f".{normalized_domain}"

    parts = urlsplit(url)
    hostname = parts.hostname
    if hostname is None:
        return url

    lower_host = hostname.lower()
    if lower_host != "bet365.com" and not lower_host.endswith(".bet365.com"):
        return url

    new_host = f"{hostname[:-4]}{normalized_domain}"
    netloc = f"{new_host}:{parts.port}" if parts.port is not None else new_host
    if parts.username is not None:
        auth = parts.username
        if parts.password is not None:
            auth = f"{auth}:{parts.password}"
        netloc = f"{auth}@{netloc}"

    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


class AccountAlreadyExistsError(Exception):
    pass


class NoAccountsError(Exception):
    pass


class AccountNotFoundError(Exception):
    pass


class AccountProxyNotConfiguredError(Exception):
    pass


class AccountApiTokenNotConfiguredError(Exception):
    pass


class AccountRepository(Protocol):
    async def add(self, account: Account) -> None: ...

    async def get_first(self) -> Account | None: ...

    async def get_by_id(self, account_id: int) -> Account | None: ...
