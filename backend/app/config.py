from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT = "dev-only-jwt-secret-change-me-32-bytes-min"
DEV_KEY = "a2V5LWZvci1sb2NhbC1kZXYtb25seS0zMi1ieXRlcyE="


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BN_", env_file=".env", extra="ignore")

    env: str = "development"
    dsn: str = "postgresql://bn_app:bn_app_dev@localhost:5432/bloodnet"
    owner_dsn: str = "postgresql://bn_owner:bn_owner_dev@localhost:5432/bloodnet"
    pool_size: int = 20
    kafka_bootstrap: str = ""  # empty = direct projection, reported as such by /health/ready
    redis_url: str = ""  # empty = per-process rate limiting
    jwt_secret: str = DEV_JWT
    access_ttl_s: int = 900
    refresh_ttl_s: int = 7 * 86400
    cookie_secure: bool = False
    # key_id:base64(32 bytes), comma separated. The FIRST key encrypts; all keys decrypt.
    pii_keys: str = Field(default=f"k1:{DEV_KEY}")
    cors_origins: str = "http://localhost:3000"
    hold_minutes: int = 30
    default_radius_km: float = 120
    max_body_bytes: int = 64 * 1024
    login_limit_per_minute: int = 10
    # forecast risk = chance that 7-day demand exceeds today's stock
    risk_critical: float = 0.5
    risk_high: float = 0.25
    risk_medium: float = 0.1
    etl_interval_s: float = 60
    forecast_interval_s: float = 6 * 3600
    n8n_webhook: str = ""  # empty = messages are shown in the app only
    n8n_key: str = "dev-n8n-key"
    n8n_url: str = "http://localhost:5678"  # links for people, as seen from their browser
    inbox_url: str = "http://localhost:8025"
    worker_metrics_port: int = 9101
    sweep_interval_s: float = 5
    # shortage thresholds: days of cover = available units / mean daily demand
    cover_critical: float = 1
    cover_high: float = 3
    cover_medium: float = 7

    def check(self) -> None:
        if self.env != "development" and (self.jwt_secret == DEV_JWT or DEV_KEY in self.pii_keys):
            raise RuntimeError("refusing to start: development secrets outside development")


@lru_cache
def settings() -> Settings:
    s = Settings()
    s.check()
    return s
