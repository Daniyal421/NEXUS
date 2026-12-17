import asyncio
import json
import logging
import threading

import pytest

from nexus.core.config import ConfigError, load_config, save_user_settings
from nexus.core.event_bus import EventBus
from nexus.core.events import Event, EventType, current_trace
from nexus.core.lifecycle import InstanceLockError, ServiceManager, SingleInstanceLock
from nexus.core.logger import redact, setup_logging
from nexus.core.paths import resolve_paths
from nexus.core.state import AssistantState, ComponentHealth, HealthStatus, StateManager


# ── events / bus ──────────────────────────────────────────────────────────


def test_event_has_trace_timestamp_and_alias():
    e = Event(EventType.USER_REQUEST, {"text": "hi"})
    assert e.trace_id and e.event_id and e.timestamp.tzinfo is not None
    assert e.name == "conversation.user_request"
    assert json.dumps(e.to_dict())


def test_event_inherits_current_trace():
    token = current_trace.set("trace-123")
    try:
        assert Event("x").trace_id == "trace-123"
    finally:
        current_trace.reset(token)


def test_bus_patterns_sync_async_and_unsubscribe():
    async def scenario():
        bus = EventBus()
        seen = []

        async def a(e):
            seen.append(("exact", e.type))

        unsub = bus.subscribe("tool.started", a)
        bus.subscribe("tool.*", lambda e: seen.append(("prefix", e.type)))
        bus.subscribe("*", lambda e: seen.append(("all", e.type)))

        await bus.publish(Event("tool.started"))
        await bus.publish(Event("voice.wake_word"))
        unsub()
        await bus.publish(Event("tool.started"))
        return seen, bus.history

    seen, history = asyncio.run(scenario())
    assert ("exact", "tool.started") in seen
    assert seen.count(("exact", "tool.started")) == 1
    assert seen.count(("prefix", "tool.started")) == 2
    assert ("all", "voice.wake_word") in seen
    assert ("prefix", "voice.wake_word") not in seen
    assert len(history) == 3


def test_bus_isolates_failing_and_slow_handlers(caplog):
    async def scenario():
        bus = EventBus(handler_timeout=0.05)
        seen = []

        def boom(e):
            raise RuntimeError("handler bug")

        async def slow(e):
            await asyncio.sleep(1)

        bus.subscribe("*", boom)
        bus.subscribe("*", slow)
        bus.subscribe("*", lambda e: seen.append(e.type))
        await bus.publish(Event("x"))
        return seen

    with caplog.at_level(logging.ERROR):
        assert asyncio.run(scenario()) == ["x"]
    assert "handler bug" in caplog.text or "failed" in caplog.text
    assert "timed out" in caplog.text


def test_bus_history_is_bounded():
    async def scenario():
        bus = EventBus(history_size=3)
        for i in range(10):
            await bus.publish(Event(f"e{i}"))
        return [e.type for e in bus.history]

    assert asyncio.run(scenario()) == ["e7", "e8", "e9"]


def test_publish_threadsafe_from_worker_thread():
    async def scenario():
        bus = EventBus()
        bus.bind_loop(asyncio.get_running_loop())
        got = asyncio.Event()
        bus.subscribe("voice.speech_started", lambda e: got.set())
        threading.Thread(target=bus.publish_threadsafe, args=(Event(EventType.SPEECH_STARTED),)).start()
        await asyncio.wait_for(got.wait(), 2)

    asyncio.run(scenario())


# ── config ────────────────────────────────────────────────────────────────


def test_defaults_and_xdg_paths(isolated_xdg):
    config = load_config()
    assert config.ai.provider == "ollama"
    assert config.paths.config_dir == isolated_xdg / "xdg_config_home" / "nexus"
    assert config.paths.database.parent == isolated_xdg / "xdg_data_home" / "nexus"


def test_user_file_and_env_override(isolated_xdg):
    paths = resolve_paths()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text('[ai]\nmodel = "llama3.2:3b"\ntemperature = 0.3\n')
    config = load_config(environ={"NEXUS__AI__TEMPERATURE": "0.9", "NEXUS__VOICE__ENABLED": "true"})
    assert config.ai.model == "llama3.2:3b"
    assert config.ai.temperature == 0.9
    assert config.voice.enabled is True


def test_bare_string_env_override():
    assert load_config(environ={"NEXUS__AI__MODEL": "gemma3:4b"}).ai.model == "gemma3:4b"


@pytest.mark.parametrize(
    "toml, message",
    [
        ('[ai]\ntemperature = "hot"\n', "ai.temperature"),
        ("[ai]\ntemperature = 5.0\n", "temperature"),
        ("[security]\nauto_approve_level = 7\n", "auto_approve_level"),
        ("version = 99\n", "newer"),
        ("[ai\n", "config.toml"),
    ],
)
def test_invalid_config_is_rejected(toml, message):
    paths = resolve_paths()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text(toml)
    with pytest.raises(ConfigError, match=message):
        load_config()


def test_unknown_keys_warn_not_crash(caplog):
    paths = resolve_paths()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text("[ai]\nmodle = 'typo'\n")
    with caplog.at_level(logging.WARNING):
        load_config()
    assert "ai.modle" in caplog.text


def test_save_user_settings_roundtrip_and_validation():
    config = save_user_settings({"ai": {"model": "llama3.2:3b"}, "voice": {"tts": {"speed": 1.2}}})
    assert config.ai.model == "llama3.2:3b" and config.voice.tts.speed == 1.2
    with pytest.raises(ConfigError):
        save_user_settings({"ai": {"temperature": 9.0}})
    with pytest.raises(ConfigError):
        save_user_settings({"ai": {"nonexistent": 1}})
    assert load_config().ai.model == "llama3.2:3b"  # bad writes left file intact


# ── state / lifecycle ─────────────────────────────────────────────────────


def test_state_manager_publishes_only_real_transitions():
    async def scenario():
        bus = EventBus()
        events = []
        bus.subscribe("system.*", lambda e: events.append(e))
        state = StateManager(bus)
        await state.set_state(AssistantState.THINKING)
        await state.set_state(AssistantState.THINKING)
        await state.set_health(ComponentHealth("ollama", HealthStatus.OK))
        await state.set_health(ComponentHealth("ollama", HealthStatus.OK))
        await state.set_health(ComponentHealth("ollama", HealthStatus.UNAVAILABLE, "down"))
        return events, state

    events, state = asyncio.run(scenario())
    assert [e.type for e in events] == [
        EventType.STATE_CHANGED,
        EventType.HEALTH_CHANGED,
        EventType.HEALTH_CHANGED,
    ]
    assert events[0].payload == {"previous": "idle", "state": "thinking", "detail": ""}
    assert state.health["ollama"].status == HealthStatus.UNAVAILABLE


class _Svc:
    def __init__(self, name, log, fail=False):
        self.name, self.log, self.fail = name, log, fail

    async def start(self):
        if self.fail:
            raise RuntimeError(f"{self.name} broke")
        self.log.append(f"start {self.name}")

    async def stop(self):
        self.log.append(f"stop {self.name}")


def test_service_manager_order_and_optional_failure():
    async def scenario():
        log = []
        state = StateManager(EventBus())
        mgr = ServiceManager(state)
        mgr.register(_Svc("a", log), required=True)
        mgr.register(_Svc("mic", log, fail=True))
        mgr.register(_Svc("b", log))
        await mgr.start_all()
        await mgr.stop_all()
        return log, state

    log, state = asyncio.run(scenario())
    assert log == ["start a", "start b", "stop b", "stop a"]
    assert state.health["mic"].status == HealthStatus.UNAVAILABLE


def test_required_service_failure_aborts_and_cleans_up():
    async def scenario():
        log = []
        mgr = ServiceManager(StateManager(EventBus()))
        mgr.register(_Svc("a", log))
        mgr.register(_Svc("core", log, fail=True), required=True)
        with pytest.raises(RuntimeError):
            await mgr.start_all()
        return log

    assert asyncio.run(scenario()) == ["start a", "stop a"]


def test_single_instance_lock(tmp_path):
    path = tmp_path / "nexus.lock"
    with SingleInstanceLock(path):
        with pytest.raises(InstanceLockError):
            SingleInstanceLock(path).acquire()
    SingleInstanceLock(path).acquire()  # released → reacquirable


# ── logging ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "secret",
    [
        "api_key=abcd1234efgh",
        "Authorization: Bearer eyJhbGciOi.payload.sig",
        "using sk-ant-0123456789abcdefABCDEF",
        'password: "hunter22"',
    ],
)
def test_redaction(secret):
    out = redact(f"connecting {secret} now")
    assert "[REDACTED]" in out
    for fragment in ("abcd1234efgh", "eyJhbGciOi", "0123456789abcdef", "hunter22"):
        assert fragment not in out


def test_json_log_file_is_redacted(tmp_path):
    log_file = setup_logging(tmp_path, "INFO", console=False)
    logging.getLogger("nexus.test").info("token=supersecretvalue ok")
    for h in logging.getLogger().handlers:
        h.flush()
    entry = json.loads(log_file.read_text().strip().splitlines()[-1])
    assert entry["logger"] == "nexus.test"
    assert "supersecretvalue" not in entry["msg"]
