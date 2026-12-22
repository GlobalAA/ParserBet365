from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    DateTime,
    Double,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import Enum as SqlEnum
from sqlalchemy.orm import Mapped, mapped_column

from bet365.domain.bet_signal import BetPlacementStatus
from bet365.infrastructure.db.base import Base


def _naive_utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class AccountModel(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    encrypted_password: Mapped[str] = mapped_column(Text)
    profile_path: Mapped[str] = mapped_column(String(512))
    encrypted_proxy: Mapped[str | None] = mapped_column(
        Text, nullable=True, default=None
    )
    encrypted_api_token: Mapped[str | None] = mapped_column(
        Text, nullable=True, default=None
    )
    domain: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    systems: Mapped[list[int] | None] = mapped_column(JSON, nullable=True, default=list)
    created_at: Mapped[datetime] = mapped_column(
        default=_naive_utc_now,
        server_default=func.now(),
    )


class BetSignalModel(Base):
    __tablename__ = "bet_signals"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "signal_id",
            name="uq_bet_signals_account_id_signal_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE")
    )
    signal_id: Mapped[int] = mapped_column(Integer)
    sport: Mapped[str] = mapped_column(String(64))
    league: Mapped[str] = mapped_column(String(255))
    home: Mapped[str] = mapped_column(String(255))
    away: Mapped[str] = mapped_column(String(255))
    bet: Mapped[str] = mapped_column(String(255))
    bet_name: Mapped[str] = mapped_column(String(255))
    odds: Mapped[float | None] = mapped_column(Double, nullable=True, default=None)
    min_odds: Mapped[float | None] = mapped_column(Double, nullable=True, default=None)
    bet_link: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    system_id: Mapped[int] = mapped_column(Integer)
    system_name: Mapped[str] = mapped_column(String(255))
    result: Mapped[str | None] = mapped_column(String(32), nullable=True, default=None)
    signal_created_at: Mapped[datetime] = mapped_column(DateTime)
    opened_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, default=None
    )
    placement_status: Mapped[BetPlacementStatus | None] = mapped_column(
        SqlEnum(
            BetPlacementStatus,
            name="bet_placement_status",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=True,
        default=None,
    )
    placed_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, default=None
    )
    created_at: Mapped[datetime] = mapped_column(
        default=_naive_utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        default=_naive_utc_now,
        server_default=func.now(),
    )
