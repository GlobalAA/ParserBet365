from decimal import Decimal
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    chrome_path: Path | None = None
    cdp_port_start: int = 9000
    cdp_connect_delay_seconds: float = 5.0
    log_level: str = "INFO"
