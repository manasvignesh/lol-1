"""Configuration management via environment variables and Pydantic Settings."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment / .env without exposing secrets."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    upstox_api_key: SecretStr = Field(default=SecretStr(""), alias="UPSTOX_API_KEY")
    upstox_api_secret: SecretStr = Field(default=SecretStr(""), alias="UPSTOX_API_SECRET")
    upstox_redirect_uri: str = Field(
        default="http://127.0.0.1:5000/callback", alias="UPSTOX_REDIRECT_URI"
    )
    upstox_access_token: SecretStr = Field(default=SecretStr(""), alias="UPSTOX_ACCESS_TOKEN")

    mode: Literal["live", "replay"] = Field(default="replay", alias="NSE_ASSISTANT_MODE")
    db_path: Path = Field(default=Path("data/nse_assistant.db"), alias="NSE_ASSISTANT_DB_PATH")
    token_cache_path: Path = Field(default=Path("tokens/upstox_token.json"))
    universe_cache_path: Path = Field(default=Path("data/nifty50_universe.json"))

    stale_threshold_sec: float = Field(default=15.0, alias="NSE_ASSISTANT_STALE_THRESHOLD_SEC")
    ws_mode: Literal["ltpc", "full"] = Field(default="ltpc")
    warmup_days: int = Field(default=5, ge=1, le=30)
    log_level: str = Field(default="INFO", alias="NSE_ASSISTANT_LOG_LEVEL")

    telegram_bot_token: SecretStr = Field(default=SecretStr(""), alias="TELEGRAM_BOT_TOKEN")
    telegram_allowed_user_ids: str = Field(default="", alias="TELEGRAM_ALLOWED_USER_IDS")
    telegram_allowed_chat_ids: str = Field(default="", alias="TELEGRAM_ALLOWED_CHAT_IDS")

    def parsed_allowed_user_ids(self) -> set[int]:
        return {int(x.strip()) for x in self.telegram_allowed_user_ids.split(",") if x.strip().isdigit()}

    def parsed_allowed_chat_ids(self) -> set[int]:
        return {int(x.strip()) for x in self.telegram_allowed_chat_ids.split(",") if x.strip().lstrip("-").isdigit()}

    def has_telegram_credentials(self) -> bool:
        return bool(self.telegram_bot_token.get_secret_value().strip() and self.parsed_allowed_chat_ids())

    def has_upstox_credentials(self) -> bool:
        """Return True if API key and secret are configured."""
        return bool(
            self.upstox_api_key.get_secret_value().strip()
            and self.upstox_api_secret.get_secret_value().strip()
        )
