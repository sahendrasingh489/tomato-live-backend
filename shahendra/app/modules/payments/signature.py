import hashlib
import hmac
import re
import time

from app.shared.errors import AppError

TOLERANCE_SECONDS = 300
_HEADER = re.compile(r"t=([0-9]{1,12}),\s*v1=([0-9a-fA-F]{64})")


def sign(secret: str, timestamp: int | str, raw_body: bytes) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()


def verify(secret: str, header: str | None, raw_body: bytes, now: float | None = None) -> None:
    """Raise unless the header is a fresh, correct signature of exactly these bytes."""
    match = _HEADER.fullmatch(header.strip()) if header else None
    if match is None:
        raise AppError("INVALID_SIGNATURE", "X-Signature is missing or malformed")
    timestamp, given = match.groups()
    # Signature first, so an unsigned caller learns nothing about the timestamp check.
    if not hmac.compare_digest(sign(secret, timestamp, raw_body), given.lower()):
        raise AppError("INVALID_SIGNATURE", "Signature does not match")
    if abs((time.time() if now is None else now) - int(timestamp)) > TOLERANCE_SECONDS:
        raise AppError("STALE_SIGNATURE", "Signature timestamp is outside the allowed window")
