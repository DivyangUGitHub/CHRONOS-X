"""Role -> permission map (§9 actor table). Checked on the server for every operation."""

from collections.abc import Iterable

READ = "read"
RAW = "read_raw"
IMPORT = "import"
FORECAST = "forecast"
DECIDE = "decide"
SIMULATE = "simulate"
EXPORT = "export"
TRAIN = "train"
PROPOSE = "propose"
APPROVE = "approve"
PAUSE = "pause_adaptation"
MANAGE = "manage_members"
AUDIT = "audit"

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "viewer": frozenset({READ}),
    "analyst": frozenset({READ, RAW, IMPORT, FORECAST, DECIDE, SIMULATE, EXPORT}),
    "ml_engineer": frozenset({READ, RAW, FORECAST, TRAIN, PROPOSE, PAUSE}),
    "reviewer": frozenset({READ, RAW, APPROVE, PAUSE, AUDIT}),
    "tenant_admin": frozenset({READ, RAW, IMPORT, SIMULATE, MANAGE, PAUSE, AUDIT}),
    "auditor": frozenset({READ, AUDIT}),
}


def effective(role: str, revoked: Iterable[str]) -> frozenset[str]:
    """Role defaults minus this member's individually revoked permissions."""
    return ROLE_PERMISSIONS.get(role, frozenset()) - set(revoked)
