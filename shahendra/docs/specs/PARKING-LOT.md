# Parking lot

Good ideas we are not building now. Move one out only through an entry in DECISIONS.

| Idea | Why not now | Bring it back when |
|---|---|---|
| Reassign when an assigned rider goes offline before pickup | Not in the brief; an admin can cancel, and ops sees `RIDER_OFFLINE` | First choice if time remains |
| Rider declines an offer | The brief defines only accept or timeout | Riders need faster hand-over |
| Auto-cancel unpaid orders | Not required; unpaid orders use no rider | Old PLACED orders become clutter |
| Real refunds | The provider is a mock; we only set `refund_due` | A real provider is used |
| Road-based ETA from a maps API | Extra cost and dependency | Straight-line estimate proves too rough |
| Location history | No feature needs it | Disputes or analytics |
| Separate worker service | One process handles this load | Worker CPU slows the API |
| Geographic sharding | One city fits one Redis key | More cities |
| Refresh tokens, password reset | Not assessed | Real users |
| Metrics dashboards | Logs and the simulator report are enough | Running in production |
