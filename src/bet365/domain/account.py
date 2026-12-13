from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Account:
    email: str
    encrypted_password: str
    profile_path: str
    encrypted_proxy: str | None = None


class AccountAlreadyExistsError(Exception):
    pass


class NoAccountsError(Exception):
    pass


class AccountRepository(Protocol):
    async def add(self, account: Account) -> None: ...

    async def get_first(self) -> Account | None: ...
