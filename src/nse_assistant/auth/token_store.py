"""Secure Upstox OAuth2 credential & daily token lifecycle management."""

import json
import os
from datetime import datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlencode

import upstox_client
from pydantic import BaseModel

from nse_assistant.config import Settings
from nse_assistant.models import IST


class CachedToken(BaseModel):
    """Stored Upstox access token with IST expiry metadata."""

    access_token: str
    created_at_ist: datetime
    expires_at_ist: datetime


def compute_upstox_expiry_ist(issued_at: datetime) -> datetime:
    """Upstox access tokens expire daily at 03:30 AM IST."""
    ts = issued_at.astimezone(IST) if issued_at.tzinfo else issued_at.replace(tzinfo=IST)
    cutoff_today = datetime.combine(ts.date(), time(3, 30), tzinfo=IST)
    if ts < cutoff_today:
        return cutoff_today
    return cutoff_today + timedelta(days=1)


class UpstoxAuthManager:
    """Manages Upstox API v2 authentication without exposing or committing secrets."""

    AUTH_URL = "https://api.upstox.com/v2/login/authorization/dialog"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def build_login_url(self) -> str:
        """Build the interactive Upstox OAuth2 authorization URL."""
        if not self.settings.has_upstox_credentials():
            raise ValueError("UPSTOX_API_KEY and UPSTOX_API_SECRET must be configured in .env")
        params = urlencode(
            {
                "response_type": "code",
                "client_id": self.settings.upstox_api_key.get_secret_value(),
                "redirect_uri": self.settings.upstox_redirect_uri,
            }
        )
        return f"{self.AUTH_URL}?{params}"

    def exchange_code(self, auth_code: str) -> CachedToken:
        """Exchange an OAuth authorization code for a daily access token."""
        if not self.settings.has_upstox_credentials():
            raise ValueError("UPSTOX_API_KEY and UPSTOX_API_SECRET must be configured in .env")
        api = upstox_client.LoginApi()
        resp = api.token(
            api_version="2.0",
            code=auth_code.strip(),
            client_id=self.settings.upstox_api_key.get_secret_value(),
            client_secret=self.settings.upstox_api_secret.get_secret_value(),
            redirect_uri=self.settings.upstox_redirect_uri,
            grant_type="authorization_code",
        )
        now = datetime.now(IST)
        cached = CachedToken(
            access_token=resp.access_token,
            created_at_ist=now,
            expires_at_ist=compute_upstox_expiry_ist(now),
        )
        self.save_token(cached)
        return cached

    def save_token(self, token: CachedToken) -> None:
        """Persist token locally with restricted permissions when supported."""
        path: Path = self.settings.token_cache_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(token.model_dump_json(indent=2), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def get_valid_access_token(self, now: datetime | None = None) -> str | None:
        """Return a non-expired access token from env or local cache, or None."""
        env_token = self.settings.upstox_access_token.get_secret_value().strip()
        if env_token:
            return env_token
        path = self.settings.token_cache_path
        if not path.exists():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            cached = CachedToken.model_validate(raw)
        except Exception:
            return None
        current = now.astimezone(IST) if now else datetime.now(IST)
        if current >= cached.expires_at_ist:
            return None
        return cached.access_token

    def create_api_client(self, access_token: str | None = None) -> upstox_client.ApiClient:
        """Construct an authenticated Upstox ApiClient."""
        token = access_token or self.get_valid_access_token()
        if not token:
            raise RuntimeError(
                "No valid Upstox access token available. Run `nse-assistant --mode auth` "
                "or set UPSTOX_ACCESS_TOKEN in .env."
            )
        cfg = upstox_client.Configuration()
        cfg.access_token = token
        return upstox_client.ApiClient(cfg)
