from pathlib import Path

from pydantic import SecretStr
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
    start_url: str = "https://www.bet365.com/#/IP/B1"
    chrome_path: Path | None = None
    cdp_port_start: int = 9000
    cdp_connect_delay_seconds: float = 5.0
