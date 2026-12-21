from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from bet365.domain.account import Account, AccountAlreadyExistsError
from bet365.infrastructure.db.models import AccountModel
from bet365.infrastructure.db.session import SessionFactory, session_scope


class SqlAlchemyAccountRepository:
    def __init__(self, factory: SessionFactory) -> None:
        self._factory = factory

    @staticmethod
    def _to_domain(row: AccountModel) -> Account:
        return Account(
            id=row.id,
            email=row.email,
            encrypted_password=row.encrypted_password,
            profile_path=row.profile_path,
            encrypted_proxy=row.encrypted_proxy,
            encrypted_api_token=row.encrypted_api_token,
            domain=row.domain,
            systems=tuple(row.systems or ()),
        )

    async def add(self, account: Account) -> None:
        async with session_scope(self._factory) as session:
            session.add(
                AccountModel(
                    email=account.email,
                    encrypted_password=account.encrypted_password,
                    profile_path=account.profile_path,
                    encrypted_proxy=account.encrypted_proxy,
                    encrypted_api_token=account.encrypted_api_token,
                    domain=account.domain,
                    systems=list(account.systems),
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
            return self._to_domain(row)

    async def get_by_id(self, account_id: int) -> Account | None:
        async with session_scope(self._factory) as session:
            row = await session.get(AccountModel, account_id)
            if row is None:
                return None
            return self._to_domain(row)
