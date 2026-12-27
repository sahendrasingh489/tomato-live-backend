from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints


def no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("must not contain NUL characters")  # Postgres text cannot store them
    return value


Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200), AfterValidator(no_nul)
]
# Redis GEO cannot store latitudes beyond 85.05 degrees.
Lat = Annotated[float, Field(ge=-85.05, le=85.05, allow_inf_nan=False)]
Lng = Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)]


class StrictBody(BaseModel):
    """Request body that rejects unknown fields, so typos are reported and not ignored."""

    model_config = ConfigDict(extra="forbid")


class Point(BaseModel):
    lat: Lat
    lng: Lng
