import hashlib
import hmac

import pytest

from app.config import Settings, load_settings
from app.main import create_app
from app.modules.payments.signature import verify
from app.shared.errors import AppError
from app.shared.geo import distance_m, random_near
from app.shared.types import Point

VALID = {"redis_url": "redis://x", "jwt_secret": "s" * 32, "payment_webhook_secret": "whsec_test"}


def test_missing_variables_are_named(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    monkeypatch.chdir(str(tmp_path))  # no .env here
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("JWT_SECRET", "too-short-value")
    with pytest.raises(SystemExit) as err:
        load_settings()
    assert "DATABASE_URL" in str(err.value)
    assert "JWT_SECRET" in str(err.value)
    assert "too-short-value" not in str(err.value)


@pytest.mark.parametrize("scheme", ["postgres", "postgresql"])
def test_host_database_urls_get_the_async_driver(scheme: str) -> None:
    settings = Settings(_env_file=None, database_url=f"{scheme}://u:p@h/db", **VALID)
    assert settings.sqlalchemy_url == "postgresql+asyncpg://u:p@h/db"


def test_distance_is_close_to_known_value() -> None:
    # India Gate to Red Fort is about 5 km in a straight line.
    assert distance_m(Point(lat=28.6129, lng=77.2295), Point(lat=28.6562, lng=77.2410)) == pytest.approx(
        4950, rel=0.02
    )


def test_random_points_stay_in_the_circle() -> None:
    center = Point(lat=28.6, lng=77.2)
    assert all(distance_m(center, random_near(center, 2000)) <= 2010 for _ in range(500))


def test_signature_matches_the_brief() -> None:
    # Computed here straight from the brief's formula, not with our own helper.
    raw = b'{"id":"evt_1"}'
    digest = hmac.new(b"whsec_x", b"1700000000." + raw, hashlib.sha256).hexdigest()
    header = f"t=1700000000,v1={digest}"
    verify("whsec_x", header, raw, now=1_700_000_300)
    for now in (1_700_000_301, 1_699_999_699):
        with pytest.raises(AppError) as err:
            verify("whsec_x", header, raw, now=now)
        assert err.value.code == "STALE_SIGNATURE"


def test_a_key_turns_the_assistant_on() -> None:
    settings = {"database_url": "postgresql://x", "redis_url": "redis://x", "jwt_secret": "x" * 32}
    settings |= {"payment_webhook_secret": "whsec_test", "support_model": "claude-haiku-5-5"}
    assert create_app(Settings(_env_file=None, anthropic_api_key=None, **settings)).state.assistant is None
    assistant = create_app(Settings(_env_file=None, anthropic_api_key="k", **settings)).state.assistant
    assert (assistant.model, assistant.client.api_key) == ("claude-haiku-5-5", "k")
