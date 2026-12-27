import uuid

RIDERS_GEO = "riders:geo"
RIDERS_SEEN = "riders:seen"
DISPATCH_QUEUE = "queue:dispatch"
RECONCILE_TURN = "turn:reconcile"
CHANNEL_PATTERN = "ch:*"


def order_channel(order_id: uuid.UUID | str) -> str:
    return f"ch:order:{order_id}"


def rider_channel(rider_id: uuid.UUID | str) -> str:
    return f"ch:rider:{rider_id}"


def rate_key(name: str, caller: str, window: int) -> str:
    return f"rl:{name}:{caller}:{window}"
