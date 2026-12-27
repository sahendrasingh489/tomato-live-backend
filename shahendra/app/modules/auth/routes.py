import uuid
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Request
from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Rider, Role, User
from app.db.session import SessionDep
from app.modules.auth.security import CurrentUser, create_token, hash_password, verify_password
from app.shared.errors import AppError, error_docs
from app.shared.types import Lat, Lng, StrictBody, Text

router = APIRouter(prefix="/api/auth", tags=["auth"])

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=254,
        pattern=r"^[^@\s\x00]+@[^@\s\x00]+\.[^@\s\x00]+$",
    ),
]
# Encoding checks for characters that cannot be UTF-8, which would otherwise fail inside hashing.
Password = Annotated[str, Field(min_length=8, max_length=200), AfterValidator(lambda v: v.encode().decode())]


class RegisterBody(StrictBody):
    role: Literal[Role.customer, Role.restaurant, Role.rider]
    name: Text
    email: Email
    password: Password
    lat: Lat | None = Field(default=None, description="Required for restaurants")
    lng: Lng | None = None
    capacity: int = Field(default=2, ge=1, le=10, description="Riders only")

    @model_validator(mode="after")
    def check_location(self) -> Self:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must be given together")
        if self.role is Role.restaurant and self.lat is None:
            raise ValueError("restaurants need lat and lng")
        return self


class LoginBody(StrictBody):
    email: Email
    password: Annotated[str, Field(max_length=200)]


class UserOut(BaseModel):
    id: uuid.UUID
    role: Role
    name: str
    email: str


class ProfileOut(UserOut):
    lat: float | None = Field(description="Saved address of a customer or restaurant")
    lng: float | None


class SessionOut(BaseModel):
    token: str
    user: UserOut


def _session(request: Request, user_id: uuid.UUID, role: Role, name: str, email: str) -> SessionOut:
    token = create_token(user_id, role, request.app.state.settings.jwt_secret)
    return SessionOut(token=token, user=UserOut(id=user_id, role=role, name=name, email=email))


@router.post("/register", status_code=201, responses=error_docs(409))
async def register(body: RegisterBody, request: Request, db: SessionDep) -> SessionOut:
    password_hash = await hash_password(body.password)
    is_rider = body.role is Role.rider
    async with db.begin():
        user_id = await db.scalar(
            pg_insert(User)
            .values(
                role=body.role,
                name=body.name,
                email=body.email,
                password_hash=password_hash,
                lat=None if is_rider else body.lat,
                lng=None if is_rider else body.lng,
            )
            .on_conflict_do_nothing(index_elements=[User.email])
            .returning(User.id)
        )
        if user_id is None:
            raise AppError("EMAIL_TAKEN", "An account with this email already exists")
        if is_rider:
            await db.execute(insert(Rider).values(user_id=user_id, capacity=body.capacity))
    return _session(request, user_id, body.role, body.name, body.email)


@router.post("/login", responses=error_docs(401))
async def login(body: LoginBody, request: Request, db: SessionDep) -> SessionOut:
    async with db.begin():
        user = await db.scalar(select(User).where(User.email == body.email))
    if not await verify_password(body.password, user.password_hash if user else None) or user is None:
        raise AppError("INVALID_CREDENTIALS", "Wrong email or password")
    return _session(request, user.id, user.role, user.name, user.email)


@router.get("/me", responses=error_docs(401))
async def me(user: CurrentUser, db: SessionDep) -> ProfileOut:
    async with db.begin():
        found = await db.get(User, user.id)
    if found is None:
        raise AppError("UNAUTHENTICATED", "This account no longer exists")
    return ProfileOut(
        id=found.id, role=found.role, name=found.name, email=found.email, lat=found.lat, lng=found.lng
    )


async def seed_admin(db: AsyncSession, email: str, password: str) -> None:
    """Admins cannot register, so one is created from the environment at startup."""
    values = {
        "role": Role.admin,
        "name": "Admin",
        "email": email.strip().lower(),
        "password_hash": await hash_password(password),
    }
    async with db.begin():
        await db.execute(pg_insert(User).values(values).on_conflict_do_nothing(index_elements=[User.email]))
