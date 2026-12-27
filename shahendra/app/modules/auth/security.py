import asyncio
import hashlib
import hmac
import os
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.db.models import Role
from app.shared.errors import AppError

TOKEN_TTL = timedelta(hours=24)
SCRYPT = {"n": 2**14, "r": 8, "p": 1}

bearer = HTTPBearer(auto_error=False, description="Token from login or the test hook")


@dataclass(frozen=True)
class Principal:
    id: uuid.UUID
    role: Role


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT["n"], r=SCRYPT["r"], p=SCRYPT["p"])


async def hash_password(password: str) -> str:
    salt = os.urandom(16)
    # In a thread: scrypt takes tens of milliseconds and would block every other request.
    digest = await asyncio.to_thread(_scrypt, password, salt)
    return f"{salt.hex()}${digest.hex()}"


async def verify_password(password: str, stored: str | None) -> bool:
    # With no stored hash, do the same work anyway so timing does not reveal which emails exist.
    salt_hex, digest_hex = (stored or f"{'00' * 16}${'00' * 64}").split("$")
    digest = await asyncio.to_thread(_scrypt, password, bytes.fromhex(salt_hex))
    return hmac.compare_digest(digest, bytes.fromhex(digest_hex)) and stored is not None


def create_token(user_id: uuid.UUID, role: Role, secret: str) -> str:
    now = datetime.now(UTC)
    claims = {"sub": str(user_id), "role": role.value, "iat": now, "exp": now + TOKEN_TTL}
    return jwt.encode(claims, secret, algorithm="HS256")


def decode_token(token: str, secret: str) -> Principal:
    try:
        claims = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
        return Principal(id=uuid.UUID(claims["sub"]), role=Role(claims["role"]))
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise AppError("UNAUTHENTICATED", "Token is invalid or expired") from None


async def current_user(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> Principal:
    if credentials is None:
        raise AppError("UNAUTHENTICATED", "Missing bearer token")
    return decode_token(credentials.credentials, request.app.state.settings.jwt_secret)


CurrentUser = Annotated[Principal, Depends(current_user)]


def require(*roles: Role) -> Callable[[Principal], Awaitable[Principal]]:
    async def check(user: CurrentUser) -> Principal:
        if user.role not in roles:
            raise AppError("FORBIDDEN", f"Only these roles can do this: {', '.join(roles)}")
        return user

    return check
