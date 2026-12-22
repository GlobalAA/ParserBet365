from decimal import Decimal
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from bet365.domain.bet_signal import DEFAULT_MAX_SIGNAL_AGE_SECONDS


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BET365_",
        env_file=".env",
        extra="ignore",
    )

    database_url: SecretStr
    encryption_key: SecretStr = SecretStr("")
    partner_api_url: str = "https://aibetting.live/partner"
    partner_ws_url: str = "wss://aibetting.live"
    start_url: str = "https://www.bet365.com/#/IP/B1"
    stake_amount: Decimal = Field(default=Decimal(20), gt=0)
    signal_max_age_seconds: int = Field(
        default=DEFAULT_MAX_SIGNAL_AGE_SECONDS,
        gt=0,
    )
    chrome_path: Path | None = None
    cdp_port_start: int = 9000
    cdp_connect_delay_seconds: float = 5.0
    log_level: str = "INFO"
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_chat_id: str = ""
