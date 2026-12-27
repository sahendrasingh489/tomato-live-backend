import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.db.models import Role
from app.modules.auth.security import Principal, require
from app.modules.locations.service import record_pings
from app.redis.client import RedisDep
from app.shared.errors import AppError, error_docs
from app.shared.types import Point

router = APIRouter(prefix="/api/riders", tags=["riders"], responses=error_docs(401, 403))


async def own_rider(
    rider_id: uuid.UUID, user: Annotated[Principal, Depends(require(Role.rider))]
) -> uuid.UUID:
    if user.id != rider_id:
        raise AppError("FORBIDDEN", "This is another rider")
    return rider_id


OwnRider = Annotated[uuid.UUID, Depends(own_rider)]


class LocationOut(BaseModel):
    ok: bool = True


@router.post("/{rider_id}/location")
async def update_location(body: Point, rider: OwnRider, redis: RedisDep) -> LocationOut:
    """Send every 5 seconds. A rider silent for 60 seconds is offline and gets no offers."""
    await record_pings(redis, [(rider, body)])
    return LocationOut()
