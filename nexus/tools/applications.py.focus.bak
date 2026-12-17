
import json
import shutil
import subprocess
import time


class ApplicationError(RuntimeError):
    pass


APPLICATIONS = {
    "zen": "zen-browser",
    "firefox": "firefox",
    "terminal": "kitty",
    "files": "thunar",
}

WINDOW_CLASSES = {
    "zen": {"zen", "zen-browser"},
    "firefox": {"firefox", "firefox-esr"},
    "terminal": {"kitty"},
    "files": {"thunar"},
}

WINDOW_WAIT_SECONDS = 5.0
WINDOW_POLL_INTERVAL = 0.25


def _match_application(window: dict[str, object]) -> str | None:
    """Match a Hyprland window against supported application classes."""
    app_class = str(window.get("class") or "").lower()
    initial_class = str(window.get("initial_class") or "").lower()

    for name, classes in WINDOW_CLASSES.items():
        if app_class in classes or initial_class in classes:
            return name

    return None


def get_all_windows() -> list[dict[str, object]]:
    """Return every window exposed by Hyprland, without controlling it."""
    if shutil.which("hyprctl") is None:
        raise ApplicationError("hyprctl is unavailable.")

    try:
        result = subprocess.run(
            ["hyprctl", "clients", "-j"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        clients = json.loads(result.stdout)
    except (
        subprocess.SubprocessError,
        OSError,
        json.JSONDecodeError,
    ) as exc:
        raise ApplicationError(
            f"Could not query Hyprland windows: {exc}"
        ) from exc

    if not isinstance(clients, list):
        raise ApplicationError("Hyprland returned an invalid window list.")

    windows = []

    for client in clients:
        if not isinstance(client, dict):
            continue

        workspace = client.get("workspace")
        if not isinstance(workspace, dict):
            workspace = {}

        windows.append({
            "address": str(client.get("address") or ""),
            "title": str(client.get("title") or ""),
            "class": str(client.get("class") or ""),
            "initial_class": str(client.get("initialClass") or ""),
            "pid": int(client.get("pid") or 0),
            "workspace": workspace.get("name", ""),
            "mapped": bool(client.get("mapped", False)),
            "visible": bool(client.get("visible", False)),
            "focused": int(client.get("focusHistoryID", -1) or 0) == 0,
        })

    return windows


def get_running_applications() -> list[dict[str, str | int]]:
    """Return windows belonging to the explicitly supported applications."""
    running = []

    for window in get_all_windows():
        matched_app = _match_application(window)

        if matched_app is None:
            continue

        running.append({
            "application": matched_app,
            "pid": int(window["pid"]),
            "title": str(window["title"]),
            "class": str(window["class"]).lower(),
            "address": str(window["address"]),
        })

    return running



def focus_window(window_address: str) -> dict[str, str]:
    """Focus one existing Hyprland window by its verified address."""
    address = window_address.strip().lower()

    if not address.startswith("0x"):
        raise ApplicationError("A valid Hyprland window address is required.")

    windows = get_all_windows()
    matches = [
        window for window in windows
        if str(window.get("address", "")).lower() == address
    ]

    if len(matches) != 1:
        return {
            "status": "window_not_found",
            "window_address": address,
        }

    window = matches[0]

    try:
        # Hyprland's current dispatch interface parses this as Lua.
        lua_address = json.dumps(f"address:{address}")
        lua_code = f"hl.dsp.focus({{ window = {lua_address} }})"
        result = subprocess.run(
            ["hyprctl", "dispatch", lua_code],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise ApplicationError(f"Could not focus window: {exc}") from exc

    output = (result.stdout + "\\n" + result.stderr).strip()

    if result.returncode != 0 or "error:" in output.lower():
        raise ApplicationError(
            f"Hyprland rejected the focus request: {output}"
        )

    return {
        "status": "focus_requested",
        "window_address": address,
        "window_title": str(window.get("title") or ""),
        "application_class": str(window.get("class") or ""),
    }


def open_application(name: str) -> dict[str, str | int]:
    """Launch an allowlisted application and verify its window when possible."""
    name = name.strip().lower()

    if name not in APPLICATIONS:
        raise ApplicationError(
            f"Application '{name}' is not in the allowlist."
        )

    executable = APPLICATIONS[name]

    if shutil.which(executable) is None:
        raise ApplicationError(
            f"'{executable}' is not installed or not on PATH."
        )

    try:
        process = subprocess.Popen(
            [executable],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise ApplicationError(
            f"Could not launch '{name}': {exc}"
        ) from exc

    deadline = time.monotonic() + WINDOW_WAIT_SECONDS
    last_query_error = None

    while time.monotonic() < deadline:
        try:
            for window in get_running_applications():
                if window["application"] == name:
                    return {
                        "status": "window_detected",
                        "application": name,
                        "executable": executable,
                        "window_title": str(window["title"]),
                        "window_address": str(window["address"]),
                        "pid": int(window["pid"]),
                    }
            last_query_error = None
        except ApplicationError as exc:
            last_query_error = str(exc)

        time.sleep(WINDOW_POLL_INTERVAL)

    result: dict[str, str | int] = {
        "status": "launched_window_not_detected",
        "application": name,
        "executable": executable,
        "pid": process.pid,
        "waited_seconds": int(WINDOW_WAIT_SECONDS),
    }

    if last_query_error:
        result["window_query_error"] = last_query_error

    return result


def close_application(
    name: str,
    window_address: str | None = None,
) -> dict[str, str | int]:
    """Request closure of one explicitly identified supported window."""
    name = name.strip().lower()

    if name not in APPLICATIONS:
        raise ApplicationError(
            f"Application '{name}' is not in the allowlist."
        )

    if not window_address:
        return {
            "status": "window_address_required",
            "application": name,
            "windows_requested": 0,
        }

    matches = [
        app
        for app in get_running_applications()
        if app["application"] == name
        and app["address"] == window_address
    ]

    if not matches:
        return {
            "status": "window_not_found",
            "application": name,
            "windows_requested": 0,
        }

    address = str(matches[0]["address"])

    if not address.startswith("0x"):
        raise ApplicationError(
            "Refusing to close a window with an invalid address."
        )

    lua_address = json.dumps(f"address:{address}")
    lua_code = (
        "hl.dsp.window.close({ window = "
        f"{lua_address} }})"
    )

    try:
        result = subprocess.run(
            ["hyprctl", "dispatch", lua_code],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise ApplicationError(
            f"Could not close {name}: {exc}"
        ) from exc

    output = (result.stdout + "\n" + result.stderr).strip()

    if result.returncode != 0 or "error:" in output.lower():
        raise ApplicationError(
            f"Hyprland rejected the close request: {output}"
        )

    return {
        "status": "close_requested",
        "application": name,
        "window_address": address,
        "windows_requested": 1,
    }
