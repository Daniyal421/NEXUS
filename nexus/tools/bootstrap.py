
from nexus.core.permissions import PermissionLevel
from nexus.tools.applications import (
    close_application,
    get_all_windows,
    get_running_applications,
    focus_window,
    open_application,
)
from nexus.tools.executor import ToolExecutor
from nexus.tools.registry import Tool, ToolRegistry


def create_tool_executor() -> ToolExecutor:
    """Register NEXUS desktop tools with explicit permissions."""
    registry = ToolRegistry()

    registry.register(
        Tool(
            name="open_application",
            description="Launch an allowlisted desktop application: Zen Browser, Firefox, Kitty terminal, or Thunar file manager.",
            handler=open_application,
            permission=PermissionLevel.SAFE.value,
        )
    )

    registry.register(
        Tool(
            name="get_all_windows",
            description=(
                "List every window exposed by Hyprland, including "
                "applications outside the launch allowlist. "
                "Read-only; does not control windows."
            ),
            handler=get_all_windows,
            permission=PermissionLevel.SAFE.value,
        )
    )

    registry.register(
        Tool(
            name="get_running_applications",
            description=(
                "List open windows belonging to supported applications: "
                "Zen Browser, Firefox, Kitty terminal, and Thunar."
            ),
            handler=get_running_applications,
            permission=PermissionLevel.SAFE.value,
        )
    )

    registry.register(
        Tool(
            name="focus_window",
            description=(
                "Focus an existing Hyprland window using its exact address "
                "from get_all_windows."
            ),
            handler=focus_window,
            permission=PermissionLevel.SAFE.value,
        )
    )

    registry.register(
        Tool(
            name="close_application",
            description=(
                "Request closure of one explicitly identified window "
                "belonging to an allowlisted application. "
                "Requires explicit user confirmation."
            ),
            handler=close_application,
            permission=PermissionLevel.CONFIRM.value,
        )
    )

    return ToolExecutor(registry)
