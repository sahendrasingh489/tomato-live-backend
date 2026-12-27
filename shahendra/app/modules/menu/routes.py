import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.db.models import MenuItem, Role, User
from app.db.session import SessionDep
from app.modules.auth.security import CurrentUser, Principal, require
from app.shared.errors import AppError, error_docs
from app.shared.geo import M_PER_DEGREE, distance_m
from app.shared.types import Lat, Lng, Point, StrictBody, Text

router = APIRouter(prefix="/api/restaurants", tags=["menu"], responses=error_docs(401))


class MenuItemBody(StrictBody):
    name: Text
    price: Annotated[int, Field(ge=0, le=100_000_000, description="Paise")]


class MenuItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    price: int
    available: bool


class MenuOut(BaseModel):
    items: list[MenuItemOut]


class RestaurantOut(BaseModel):
    id: uuid.UUID
    name: str
    lat: float
    lng: float
    distance_m: int


class RestaurantsOut(BaseModel):
    restaurants: list[RestaurantOut]


@router.get("")
async def nearby_restaurants(
    request: Request,
    db: SessionDep,
    _: CurrentUser,
    lat: Annotated[Lat, Query()],
    lng: Annotated[Lng, Query()],
) -> RestaurantsOut:
    """The 30 nearest restaurants within the dispatch radius."""
    here, radius = Point(lat=lat, lng=lng), request.app.state.settings.dispatch_radius_m
    # Flat-earth distance in degrees: good enough to pick and sort at city scale.
    squared = func.power(User.lat - lat, 2) + func.power((User.lng - lng) * math.cos(math.radians(lat)), 2)
    async with db.begin():
        rows = await db.execute(
            select(User.id, User.name, User.lat, User.lng)
            .where(User.role == Role.restaurant, squared <= (radius / M_PER_DEGREE) ** 2)
            .order_by(squared, User.id)
            .limit(30)
        )
    return RestaurantsOut(
        restaurants=[
            RestaurantOut(
                id=i, name=name, lat=y, lng=x, distance_m=round(distance_m(here, Point(lat=y, lng=x)))
            )
            for i, name, y, x in rows
        ]
    )


@router.get("/{restaurant_id}/menu", responses=error_docs(404))
async def get_menu(restaurant_id: uuid.UUID, db: SessionDep, _: CurrentUser) -> MenuOut:
    async with db.begin():
        restaurant = await db.get(User, restaurant_id)
        if restaurant is None or restaurant.role is not Role.restaurant:
            raise AppError("NOT_FOUND", "Restaurant not found")
        rows = await db.scalars(
            select(MenuItem)
            .where(MenuItem.restaurant_id == restaurant_id)
            .order_by(MenuItem.name, MenuItem.id)
        )
        return MenuOut(items=[MenuItemOut.model_validate(m) for m in rows])


@router.post("/{restaurant_id}/menu", status_code=201, responses=error_docs(403))
async def add_menu_item(
    restaurant_id: uuid.UUID,
    body: MenuItemBody,
    db: SessionDep,
    user: Annotated[Principal, Depends(require(Role.restaurant))],
) -> MenuItemOut:
    if user.id != restaurant_id:
        raise AppError("FORBIDDEN", "This is not your restaurant")
    item = MenuItem(restaurant_id=restaurant_id, name=body.name, price=body.price, available=True)
    async with db.begin():
        db.add(item)
    return MenuItemOut.model_validate(item)
