import pytest


@pytest.fixture(autouse=True)
def isolated_xdg(tmp_path, monkeypatch):
    """Never let a test read or write the user's real NEXUS config/data."""
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(var, str(tmp_path / var.lower()))
    for name in list(__import__("os").environ):
        if name.startswith("NEXUS__"):
            monkeypatch.delenv(name)
    # nor reach (or start) the user's real mpv song: its control socket lives in the runtime dir
    from nexus.companion import mpv

    monkeypatch.setattr(mpv, "socket_path", lambda: tmp_path / "mpv.sock")
    monkeypatch.setattr(mpv, "available", lambda: False)
    return tmp_path
