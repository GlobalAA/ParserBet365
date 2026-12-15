from datetime import datetime

from sqlalchemy import JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from bet365.infrastructure.db.base import Base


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
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
