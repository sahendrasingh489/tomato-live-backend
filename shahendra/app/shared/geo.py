import math
import random

from app.shared.types import Point

EARTH_M = 6_371_000
M_PER_DEGREE = 111_320

# Assumptions, not measurements: see docs/specs/02-architecture.md (ETA).
ROAD_FACTOR = 1.4
SPEED_KMH = 20
PREP_SECONDS = 15 * 60
ASSIGN_SECONDS = 2 * 60
PICKUP_SECONDS = 3 * 60
# After this long, an unpaid order counts as stuck.
PAYMENT_SECONDS = 10 * 60


def distance_m(a: Point, b: Point) -> float:
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(b.lng - a.lng) / 2) ** 2
    )
    return 2 * EARTH_M * math.asin(min(1.0, math.sqrt(h)))


def travel_seconds(a: Point, b: Point) -> int:
    return round(distance_m(a, b) * ROAD_FACTOR / (SPEED_KMH * 1000 / 3600))


def random_near(center: Point, radius_m: float) -> Point:
    """Uniform random point in a circle, kept inside valid coordinates."""
    r = radius_m * math.sqrt(random.random())
    angle = random.uniform(0, 2 * math.pi)
    lat = center.lat + r * math.cos(angle) / M_PER_DEGREE
    lng = center.lng + r * math.sin(angle) / (M_PER_DEGREE * math.cos(math.radians(center.lat)))
    return Point(lat=max(-85.05, min(85.05, lat)), lng=(lng + 180) % 360 - 180)
