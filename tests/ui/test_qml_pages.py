"""Loads every QML file offscreen against a mock bridge: catches QML errors,
missing properties and broken layouts without a running backend."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
pytest.importorskip("PySide6.QtQuick")

from PySide6.QtCore import QUrl  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQml import QQmlComponent, QQmlEngine  # noqa: E402

from nexus.core.config import NexusConfig  # noqa: E402
from nexus.ui import settings_schema  # noqa: E402
from nexus.ui.app import QML_DIR  # noqa: E402

PAGES = ["HomePanel", "ConversationPage", "TasksPage", "MemoryPage", "RoutinesPage", "NotificationsPage", "SettingsPage", "DiagnosticsPage"]

MOCK = """
import QtQuick
QtObject {
    property string state: "thinking"
    property string stateDetail: ""
    property real micLevel: 0.4
    property real ttsLevel: 0.2
    property bool speechActive: true
    property string voiceMode: "sleep"
    property bool voiceRunning: true
    property var conversation: [{role: "user", text: "open firefox", time: "12:00"}, {role: "assistant", text: "**Done** — Firefox is open.", time: "12:00", tools: ["✓ open_application(name='firefox')"], ms: 2100}]
    property string streamingText: "Working on it"
    property var tasks: [{id: "t1", goal: "open firefox", state: "interrupted", plan: [{step: "open", status: "done"}], steps: [{tool: "open_application", summary: "open firefox", ok: true, detail: ""}], updated_at: "2026-12-17T12:00:00"}]
    property int activeTaskCount: 1
    property var health: [{name: "ollama", status: "ok", detail: "fine"}, {name: "voice", status: "degraded", detail: "x"}]
    property var approval: ({id: "a1", tool: "delete_path", summary: "delete_path(path='~/x')", level: 3, reason: "deletes files"})
    property var notifications: [{title: "Reminder", body: "stretch", priority: "normal", delivered: 1, dismissed: 0, created_at: "2026-12-17T12:00:00"}]
    property int unreadNotifications: 1
    property var memories: [{id: 1, kind: "fact", content: "likes tea", source: "user", pinned: true, created_at: "2026-12-17"}]
    property var routines: [{id: 1, name: "Morning", summary: "at 09:00 → open browser", enabled: 1, created_by: "user", last_run: null}]
    property var settingsPages: []
    property var ui: ({accent: "#6FD3FF", opacity: 0.94, reduce_motion: false})
    property var models: [{name: "qwen3:1.7b", size: "1.4 GB", params: "2.0B", caps: "completion, tools"}]
    property string activeModel: "qwen3:1.7b"
    property var diagnostics: ({checks: [{name: "ollama", status: "ok", detail: "ok", ms: 3}], resources: {process_rss_mb: 300, loaded_models: [{name: "qwen3:1.7b", processor: "CPU"}]}, audit: [{ts: "2026-12-17T12:00:00", event: "approval", approved: false, level: 3, tool: "delete_path", args: {path: "~/x"}}], paths: {database: "/x"}})
    property string graphicsApi: "OpenGL"
    property string version: "0.1.0"
    signal tokenPulse()
    signal toolActivity(string t)
    signal toast(string m, string k)
    signal windowCommand(string c)
    property int calls: 0
    function submit(t) { calls++ } function cancel() {} function activateVoice() {} function setVoiceEnabled(b) {}
    function answerApproval(i, a) {} function newConversation() {} function clearConversations() {} function copyText(t) {}
    function refreshTasks() {} function resumeTask(i) {} function refreshMemories(q) {} function addMemory(a, b, c) {}
    function updateMemory(a, b, c, d) {} function deleteMemory(i) {} function clearMemories(k) {} function exportMemories() {}
    function refreshRoutines() {} function runRoutine(i) {} function setRoutineEnabled(i, e) {} function deleteRoutine(i) {}
    function saveRoutineJson(t) { return "" } function refreshNotifications() {} function markNotificationsRead() {}
    function dismissNotifications() {} function refreshSettings() {} function setSetting(k, v) { return "" }
    function switchModel(n) {} function refreshDiagnostics() {} function refreshModels() {}
}
"""


@pytest.fixture(scope="module")
def engine():
    app = QGuiApplication.instance() or QGuiApplication([])
    eng = QQmlEngine()
    eng.addImportPath(str(QML_DIR))
    mock = QQmlComponent(eng)
    mock.setData(MOCK.encode(), QUrl())
    nexus = mock.create()
    assert nexus is not None, mock.errorString()
    pages = settings_schema.describe(NexusConfig(), {"ai.model": ["qwen3:1.7b"]})
    nexus.setProperty("settingsPages", pages)
    eng.rootContext().setContextProperty("nexus", nexus)
    yield eng, nexus, app


@pytest.mark.parametrize("name", PAGES)
def test_page_loads_without_errors(engine, name):
    eng, _, _ = engine
    warnings = []
    eng.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    comp = QQmlComponent(eng, QUrl.fromLocalFile(str(QML_DIR / f"{name}.qml")))
    obj = comp.create()
    assert obj is not None, comp.errorString()
    obj.setProperty("width", 640)
    obj.setProperty("height", 600)
    QGuiApplication.processEvents()
    assert not warnings, warnings


def test_main_window_loads(engine):
    eng, _, _ = engine
    comp = QQmlComponent(eng, QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    win = comp.create()
    assert win is not None, comp.errorString()
    win.setProperty("mode", "expanded")
    for page in range(7):
        win.setProperty("page", page)
        QGuiApplication.processEvents()


def test_settings_controls_fill_their_row(engine):
    eng, _, _ = engine
    comp = QQmlComponent(eng, QUrl.fromLocalFile(str(QML_DIR / "SettingsField.qml")))
    row = comp.createWithInitialProperties({"f": {"key": "general.assistant_name", "label": "Assistant name", "kind": "str", "value": "NEXUS", "restart": False}})
    assert row is not None, comp.errorString()
    from PySide6.QtQuick import QQuickWindow

    win = QQuickWindow()
    win.resize(600, 100)
    row.setParentItem(win.contentItem())
    row.setProperty("width", 600)
    win.show()
    for _ in range(10):
        QGuiApplication.processEvents()
    row.ensurePolished()
    field = [c for c in row.childItems() if c.isVisible() and c.metaObject().className().startswith("Field")]
    assert field and field[0].width() > 200, [(c.metaObject().className(), c.width()) for c in row.childItems()]
