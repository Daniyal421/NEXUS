from enum import StrEnum


class PermissionLevel(StrEnum):
    SAFE = "safe"
    CONFIRM = "confirm"
    BLOCKED = "blocked"


def is_action_allowed(
    level: PermissionLevel,
    confirmed: bool = False,
) -> bool:
    if level == PermissionLevel.BLOCKED:
        return False

    if level == PermissionLevel.CONFIRM:
        return confirmed

    return True
