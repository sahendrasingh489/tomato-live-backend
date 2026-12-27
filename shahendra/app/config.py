from functools import cached_property
from typing import Literal

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(min_length=1)
    redis_url: str = Field(min_length=1)
    jwt_secret: str = Field(min_length=32)
    payment_webhook_secret: str = Field(min_length=8)
    eval_hooks_enabled: bool = False
    admin_email: str | None = None
    admin_password: str | None = Field(default=None, min_length=8)
    port: int = 3000
    log_level: str = "INFO"
    # "api" serves requests without running the dispatch worker in this process.
    run_mode: Literal["all", "api"] = "all"
    # Number of processes. Python uses one CPU core per process. Any number is safe, because
    # Postgres decides every assignment, but each one opens up to db_pool_size connections.
    web_concurrency: int = Field(default=1, ge=1, le=16)
    db_pool_size: int = Field(default=10, ge=1)

    offer_timeout_seconds: float = Field(default=30, gt=0)
    reoffer_cooldown_seconds: float = Field(default=30, ge=0)
    dispatch_radius_m: float = Field(default=10_000, gt=0)
    offline_after_seconds: float = Field(default=60, gt=0)
    reconcile_interval_seconds: float = Field(default=2, gt=0)
    worker_concurrency: int = Field(default=8, ge=1)
    heartbeat_seconds: float = Field(default=15, gt=0)

    # Offer an order first to a rider already collecting a nearby one from the same restaurant.
    batching_enabled: bool = True
    batch_drop_distance_m: float = Field(default=1500, gt=0)

    rate_limits_enabled: bool = True
    # Behind a proxy every request seems to come from the proxy. Name the header it always
    # overwrites with the caller's address. Never name one that callers can set themselves.
    client_ip_header: str | None = None

    # Optional. Without a key, support answers come from templates.
    anthropic_api_key: str | None = None
    support_model: str = "claude-opus-5-6"
    support_timeout_seconds: float = Field(default=15, gt=0)

    @cached_property
    def sqlalchemy_url(self) -> str:
        """Hosts hand out postgres:// or postgresql://; SQLAlchemy needs the driver named."""
        scheme, sep, rest = self.database_url.partition("://")
        if sep and scheme in {"postgres", "postgresql"}:
            return f"postgresql+asyncpg://{rest}"
        return self.database_url


def load_settings() -> Settings:
    try:
        return Settings()  # values come from the environment
    except ValidationError as err:
        # Names and reasons only: never print the values, they include secrets.
        problems = "\n".join(f"  {'.'.join(map(str, e['loc'])).upper()}: {e['msg']}" for e in err.errors())
        raise SystemExit(f"Invalid environment:\n{problems}") from None
