from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from bet365.domain.account import Account, AccountAlreadyExistsError
from bet365.infrastructure.db.models import AccountModel
from bet365.infrastructure.db.session import SessionFactory, session_scope


class SqlAlchemyAccountRepository:
    def __init__(self, factory: SessionFactory) -> None:
        self._factory = factory

    async def add(self, account: Account) -> None:
        async with session_scope(self._factory) as session:
            session.add(
                AccountModel(
                    email=account.email,
                    encrypted_password=account.encrypted_password,
                    profile_path=account.profile_path,
                    encrypted_proxy=account.encrypted_proxy,
                )
            )
            try:
                await session.flush()
            except IntegrityError as error:
                raise AccountAlreadyExistsError(account.email) from error

    async def get_first(self) -> Account | None:
        async with session_scope(self._factory) as session:
            row = await session.scalar(
                select(AccountModel).order_by(AccountModel.id.asc()).limit(1)
            )
            if row is None:
                return None
            return Account(
                email=row.email,
                encrypted_password=row.encrypted_password,
                profile_path=row.profile_path,
                encrypted_proxy=row.encrypted_proxy,
            )
