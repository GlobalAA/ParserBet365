from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.exc import SQLAlchemyError

from bet365.domain.bet_signal import BetSignal, BetSignalStorageError
from bet365.infrastructure.db.models import BetSignalModel
from bet365.infrastructure.db.session import SessionFactory, session_scope


def _to_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class SqlAlchemyBetSignalRepository:
    def __init__(self, factory: SessionFactory) -> None:
        self._factory = factory

    async def upsert(
        self,
        account_id: int,
        signal: BetSignal,
    ) -> datetime | None:
        signal_created_at = _to_naive_utc(signal.created_at)
        now_utc = _utc_now_naive()
        try:
            async with session_scope(self._factory) as session:
                stmt = mysql_insert(BetSignalModel).values(
                    account_id=account_id,
                    signal_id=signal.id,
                    sport=signal.sport,
                    league=signal.league,
                    home=signal.home,
                    away=signal.away,
                    bet=signal.bet,
                    bet_name=signal.bet_name,
                    odds=signal.odds,
                    min_odds=signal.min_odds,
                    bet_link=signal.bet_link,
                    system_id=signal.system.id,
                    system_name=signal.system.name,
                    result=signal.result,
                    signal_created_at=signal_created_at,
                    created_at=now_utc,
                    updated_at=now_utc,
                )
                stmt = stmt.on_duplicate_key_update(
                    sport=stmt.inserted.sport,
                    league=stmt.inserted.league,
                    home=stmt.inserted.home,
                    away=stmt.inserted.away,
                    bet=stmt.inserted.bet,
                    bet_name=stmt.inserted.bet_name,
                    odds=func.coalesce(
                        stmt.inserted.odds,
                        BetSignalModel.odds,
                    ),
                    min_odds=func.coalesce(
                        stmt.inserted.min_odds,
                        BetSignalModel.min_odds,
                    ),
                    bet_link=func.coalesce(
                        stmt.inserted.bet_link,
                        BetSignalModel.bet_link,
                    ),
                    system_id=stmt.inserted.system_id,
                    system_name=stmt.inserted.system_name,
                    result=func.coalesce(
                        stmt.inserted.result,
                        BetSignalModel.result,
                    ),
                    signal_created_at=stmt.inserted.signal_created_at,
                    updated_at=now_utc,
                )
                await session.execute(stmt)
                opened_at = await session.scalar(
                    select(BetSignalModel.opened_at).where(
                        BetSignalModel.account_id == account_id,
                        BetSignalModel.signal_id == signal.id,
                    )
                )
        except (SQLAlchemyError, OSError) as error:
            detail = getattr(error, "orig", error)
            raise BetSignalStorageError(str(detail)) from error

        if opened_at is None:
            return None
        return (
            opened_at.astimezone(UTC)
            if opened_at.tzinfo is not None
            else opened_at.replace(tzinfo=UTC)
        )

    async def mark_opened(
        self,
        account_id: int,
        signal_id: int,
        opened_at: datetime,
    ) -> None:
        naive_opened_at = _to_naive_utc(opened_at)
        now_utc = _utc_now_naive()
        try:
            async with session_scope(self._factory) as session:
                await session.execute(
                    update(BetSignalModel)
                    .where(
                        BetSignalModel.account_id == account_id,
                        BetSignalModel.signal_id == signal_id,
                        BetSignalModel.opened_at.is_(None),
                    )
                    .values(opened_at=naive_opened_at, updated_at=now_utc)
                )
        except (SQLAlchemyError, OSError) as error:
            detail = getattr(error, "orig", error)
            raise BetSignalStorageError(str(detail)) from error
