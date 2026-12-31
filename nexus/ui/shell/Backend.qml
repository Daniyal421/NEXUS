pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// The shell's only link to NEXUS: a private Unix socket served by the daemon
// ($XDG_RUNTIME_DIR/nexus/shell.sock). Everything here is view state; all
// decisions (tools, risk, approvals) are made by the daemon.
Singleton {
    id: root

    readonly property string socketPath: (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/nexus/shell.sock"

    property bool online: false
    property string state: "idle"          // idle | listening | processing | thinking | executing | awaiting_approval | speaking | error
    property string detail: ""
    property string voiceMode: "off"       // off | sleep | listen | followup
    property bool voiceRunning: false
    property string wakeWord: "nexus"
    property string name: "NEXUS"          // what the assistant is called ("call yourself …")
    property bool wakeEnabled: true
    property string model: ""
    property var timers: []                // running timers/focus, soonest first
    property bool micMuted: false          // the system microphone is muted
    property string observing: ""          // a screen-watch session is running (its goal)
    property bool clipping: false          // the screen replay buffer is on
    property var point: null               // "where do I click?": {monitor, x, y, w, h, label}
    property var models: []
    property string accent: ""
    property bool adaptiveColors: true
    property bool islandPresent: false
    property bool cuteEnabled: true        // false: cute mode is switched off in settings
    property string mode: ""               // cute | normal (personality + voice preset)     // tide-island is showing NEXUS; the corner capsule hides
    property bool reduceMotion: false
    property bool hudOnWake: true          // the wake word brings up the HUD
    property bool hudBoot: true            // start-up sequence when NEXUS comes online
    property bool hudSounds: true          // small UI sounds
    property var sys: null                 // live system numbers while the HUD is open (see telemetry.py)
    property string position: "top-right"
    property string version: ""
    property string configFile: ""

    property real micLevel: 0
    property real ttsLevel: 0
    property bool speech: false
    property real lastLevelAt: 0

    // the exchange in progress (or the last one)
    property string heard: ""
    property string request: ""
    property string streaming: ""
    property string reply: ""
    property bool replyOk: true
    property bool active: false            // a request is being handled
    property real finishedAt: 0
    property var approval: null
    property string toast: ""
    property string toastKind: "info"

    readonly property ListModel conversation: ListModel {}
    readonly property ListModel steps: ListModel {}
    readonly property ListModel tasks: ListModel {}
    readonly property ListModel health: ListModel {}
    property var library: []               // Memory library items: {id, title, kind, tags, enabled, status, error, chunks}
    property var librarySearch: null       // {query, items} while searching
    property var libraryText: null         // {id, text} of the item being viewed
    property var away: ({ on: false })    // Away mode: {on, since, steps, agentsRunning, pausedAgents, minBattery}
    property var remote: ({ enabled: false, running: false, devices: [] })  // the phone app: {running, url, listen, devices, connected}
    property var remotePair: null          // a pairing code being shown: {code, qr, link, seconds}
    property var memoryFacts: []           // remembered facts: {id, kind, content, pinned, created}
    property var _usedFiles: []            // library items used for the request in flight
    function libraryCommand(action, extra) { return send(Object.assign({ cmd: "library", action: action }, extra || {})); }
    function memoriesCommand(action, extra) { return send(Object.assign({ cmd: "memories", action: action }, extra || {})); }
    property var agentSchedules: []        // scheduled agent goals: {id, text, next_run}
    property var agents: []                // agent runs, newest first: {id, goal, state, steps, log, report}
    readonly property var activeAgent: {
        for (let i = 0; i < agents.length; i++)
            if (["planning", "running", "paused"].indexOf(agents[i].state) >= 0) return agents[i];
        return null;
    }
    function agentCommand(action, id, goal) { return send({ cmd: "agent", action: action, id: id || "", goal: goal || "" }); }
    function _mergeAgent(run) {
        const list = agents.filter(r => r.id !== run.id);
        list.unshift(run);
        list.sort((a, b) => b.created - a.created);
        agents = list.slice(0, 10);
    }

    readonly property bool working: online && (active || ["processing", "thinking", "executing", "awaiting_approval"].indexOf(state) >= 0)
    readonly property bool listening: online && (state === "listening" || voiceMode === "listen")
    readonly property bool speaking: online && state === "speaking"
    readonly property string currentStep: {
        for (let i = steps.count - 1; i >= 0; i--) {
            const s = steps.get(i);
            if (s.phase === "started")
                return s.summary;
        }
        return "";
    }

    signal controlCommand(string command, string page)
    signal wakeDetected()
    signal requestStarted()
    signal proactive()
    property string headsUp: ""        // kind of the last unprompted message (cleared by the next request)

    function reportIdle(idle) { send({ cmd: "idle", idle: idle }); }

    function send(obj) {
        if (!online)
            return false;
        sock.write(JSON.stringify(obj) + "\n");
        sock.flush();
        return true;
    }
    function submit(text) {
        text = String(text || "").trim();
        if (text.length === 0)
            return false;
        return send({ cmd: "submit", text: text });
    }
    function talk() { return send({ cmd: "activate" }); }
    function explainSelection() { return send({ cmd: "explain" }); }
    function setMode(name) { return send({ cmd: "mode", name: name }); }
    function cancel() { return send({ cmd: "cancel" }); }
    function answer(id, approved) { return send({ cmd: "approve", id: id, approved: approved }); }
    function setVoice(enabled) { return send({ cmd: "voice", enabled: enabled }); }
    function newConversation() { return send({ cmd: "new" }); }
    function refreshModels() { return send({ cmd: "models" }); }
    function switchModel(name) { return send({ cmd: "model", name: name }); }

    function showToast(text, kind) {
        toast = text;
        toastKind = kind || "info";
        toastTimer.restart();
    }

    function _reset() {
        islandPresent = false;
        state = "idle";
        detail = "";
        active = false;
        micLevel = 0;
        ttsLevel = 0;
        approval = null;
        voiceMode = "off";
        voiceRunning = false;
    }

    function _setList(model, rows) {
        model.clear();
        for (const r of rows || [])
            model.append(r);
    }

    function _mergeTask(task) {
        for (let i = 0; i < tasks.count; i++) {
            if (tasks.get(i).id === task.id) {
                tasks.remove(i);
                break;
            }
        }
        tasks.insert(0, {
            id: String(task.id || ""),
            goal: String(task.goal || ""),
            status: String(task.state || ""),
            steps: (task.steps || []).length,
            error: String(task.error || "")
        });
        while (tasks.count > 15)
            tasks.remove(tasks.count - 1);
    }

    function _handle(m) {
        switch (m.t) {
        case "hello":
            state = m.state || "idle";
            detail = m.detail || "";
            voiceMode = m.voice || "off";
            voiceRunning = !!m.voiceRunning;
            wakeWord = m.wakeWord || "nexus";
            name = m.name || "NEXUS";
            hudOnWake = m.hudOnWake !== false;
            hudBoot = m.hudBoot !== false;
            hudSounds = m.hudSounds !== false;
            wakeEnabled = m.wakeEnabled !== false;
            model = m.model || "";
            accent = m.accent || "";
            adaptiveColors = m.adaptiveColors !== false;
            islandPresent = !!m.island;
            mode = m.mode || "";
            cuteEnabled = m.cuteEnabled !== false;
            timers = m.timers || [];
            micMuted = m.micMuted === true;
            reduceMotion = !!m.reduceMotion;
            position = m.position || "top-right";
            version = m.version || "";
            configFile = m.configFile || "";
            approval = m.approval || null;
            conversation.clear();
            for (const c of m.conversation || [])
                conversation.append({ role: c.role, text: c.text, time: c.time || "", tools: "", ok: true });
            tasks.clear();
            for (const t of m.tasks || [])
                _mergeTask(t);
            _setList(health, m.health);
            agents = m.agents || [];
            agentSchedules = m.agentSchedules || [];
            library = m.library || [];
            away = m.away || ({ on: false });
            remote = m.remote || ({ enabled: false, running: false, devices: [] });
            break;
        case "away":
            away = m;
            break;
        case "remote":
            remote = m;
            break;
        case "remote_pair":
            remotePair = m;
            break;
        case "agent":
            if (m.run) _mergeAgent(m.run);
            break;
        case "library":
            library = m.items || [];
            break;
        case "library_search":
            librarySearch = { query: m.query, items: m.items || [] };
            break;
        case "library_text":
            libraryText = { id: m.id, text: m.text || "" };
            break;
        case "library_used":
            _usedFiles = m.items || [];
            break;
        case "memories":
            memoryFacts = m.items || [];
            break;
        case "agent_schedules":
            agentSchedules = m.items || [];
            break;
        case "agents":
            agents = m.runs || [];
            break;
        case "state":
            state = m.state;
            detail = m.detail || "";
            if (m.state === "idle" && active && streaming === "" && reply !== "")
                active = false;
            break;
        case "voice":
            voiceMode = m.mode || "off";
            voiceRunning = !!m.running || voiceMode !== "off";
            break;
        case "hud_prefs":
            hudOnWake = m.hudOnWake; hudBoot = m.hudBoot; hudSounds = m.hudSounds;
            break;
        case "sys":
            sys = m;
            break;
        case "level":
            micLevel = m.mic || 0;
            ttsLevel = m.tts || 0;
            speech = !!m.speech;
            lastLevelAt = Date.now();
            break;
        case "wake":
            heard = "";
            wakeDetected();
            break;
        case "heard":
            heard = m.text || "";
            break;
        case "user":
            request = m.text || "";
            heard = "";
            streaming = "";
            reply = "";
            replyOk = true;
            steps.clear();
            active = true;
            conversation.append({ role: "user", text: request, time: m.time || "", tools: "", ok: true });
            headsUp = "";
            requestStarted();
            break;
        case "chunk":
            streaming += m.text || "";
            break;
        case "retract":
            streaming = "";
            break;
        case "reply": {
            reply = m.text || streaming;
            replyOk = m.ok !== false;
            streaming = "";
            active = false;
            finishedAt = Date.now();
            const done = [];
            for (let i = 0; i < steps.count; i++) {
                const s = steps.get(i);
                if (s.phase !== "started")
                    done.push((s.phase === "completed" ? "✓ " : "✗ ") + s.summary);
            }
            if (_usedFiles.length)
                done.push("📎 Used from memory: " + _usedFiles.join(" · "));
            _usedFiles = [];
            if (reply !== "")
                conversation.append({ role: "assistant", text: reply, time: m.time || "", tools: done.join("\n"), ok: replyOk });
            break;
        }
        case "proactive": {
            // NEXUS spoke up on its own
            request = "";
            heard = "";
            streaming = "";
            steps.clear();
            reply = m.text || "";
            replyOk = true;
            headsUp = m.kind || "heads-up";
            finishedAt = Date.now();
            conversation.append({ role: "assistant", text: reply, time: m.time || "", tools: "", ok: true });
            proactive();
            break;
        }
        case "tool": {
            // a completion replaces its own "started" row
            if (m.phase !== "started") {
                for (let i = steps.count - 1; i >= 0; i--) {
                    const s = steps.get(i);
                    if (s.phase === "started" && s.tool === m.tool) {
                        steps.set(i, { phase: m.phase, tool: m.tool, summary: m.summary });
                        return;
                    }
                }
            }
            steps.append({ phase: m.phase, tool: m.tool, summary: m.summary });
            break;
        }
        case "approval":
            approval = m;
            break;
        case "approval_done":
            if (approval && approval.id === m.id)
                approval = null;
            break;
        case "task":
            _mergeTask(m.task || {});
            break;
        case "health":
            _setList(health, m.items);
            break;
        case "models":
            models = m.models || [];
            model = m.active || model;
            break;
        case "cleared":
            conversation.clear();
            steps.clear();
            request = "";
            reply = "";
            streaming = "";
            break;
        case "point":
            point = m;
            pointTimer.restart();
            break;
        case "observe":
            observing = m.on ? (m.goal || "something") : "";
            break;
        case "clipping":
            clipping = m.on === true;
            break;
        case "card":
            conversation.append({ role: "card", text: JSON.stringify(m.card || {}), time: m.time || "", tools: "", ok: true });
            break;
        case "toast":
            showToast(m.text || "", m.kind);
            break;
        case "control":
            controlCommand(m.command || "", m.page || "");
            break;
        case "island":
            islandPresent = !!m.present;
            break;
        case "mode":
            mode = m.mode || "";
            break;
        case "name":
            name = m.name || "NEXUS";
            if (m.wakeWord) wakeWord = m.wakeWord;
            break;
        case "timers":
            timers = m.items || [];
            break;
        case "mic":
            micMuted = m.muted === true;
            if (micMuted) showToast("Your microphone is muted, so I can't hear you");
            break;
        }
    }

    Socket {
        id: sock
        path: root.socketPath
        connected: true

        onConnectionStateChanged: {
            root.online = connected;
            if (!connected)
                root._reset();
        }

        parser: SplitParser {
            splitMarker: "\n"
            onRead: data => {
                let msg;
                try {
                    msg = JSON.parse(data);
                } catch (e) {
                    return;
                }
                root._handle(msg);
            }
        }
    }

    // reconnect whenever the daemon (re)starts
    Timer {
        interval: 2000
        running: !sock.connected
        repeat: true
        onTriggered: {
            sock.connected = false;
            sock.connected = true;
        }
    }

    // levels decay if the daemon stops streaming them (it skips silence)
    Timer {
        interval: 120
        running: root.micLevel > 0 || root.ttsLevel > 0
        repeat: true
        onTriggered: {
            if (Date.now() - root.lastLevelAt < 150)
                return;
            root.micLevel *= 0.6;
            root.ttsLevel *= 0.6;
            if (root.micLevel < 0.01) root.micLevel = 0;
            if (root.ttsLevel < 0.01) root.ttsLevel = 0;
        }
    }

    Timer {
        id: pointTimer
        interval: 7000
        onTriggered: root.point = null
    }
    Timer {
        id: toastTimer
        interval: 5000
        onTriggered: root.toast = ""
    }
}
