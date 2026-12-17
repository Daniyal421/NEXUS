# NEXUS voice UI — first vertical slice

This is the first actual UI slice: a Quickshell overlay and a Python IPC bridge.
It does not claim the STT/agent/TTS pipeline is already wired; that is the next
integration task.

## Install

Copy `quickshell/nexus/shell.qml` to
`~/.config/quickshell/nexus/shell.qml`, then run:

```fish
qs -c nexus
```

With Quickshell running, test the live state display:

```fish
qs -c nexus ipc show
qs -c nexus ipc call nexus setState listening "Listening for your command"
qs -c nexus ipc call nexus setUserText "Open Firefox"
qs -c nexus ipc call nexus setState thinking "Planning the action"
qs -c nexus ipc call nexus setAssistantText "Opening Firefox."
qs -c nexus ipc call nexus setState executing "Opening Firefox"
qs -c nexus ipc call nexus setState speaking "Responding"
qs -c nexus-ui hide
qs -c nexus-ui show
```

Copy `nexus/voice/ui_bridge.py` into the project's `nexus/voice/` directory.
The backend can then call `NexusUIBridge().set_state(...)` and update the two
transcript fields from the voice-session orchestrator.

## Vulkan

Qt Quick uses the Qt Rendering Hardware Interface. Try
`QSG_RHI_BACKEND=vulkan qs -c nexus` and inspect Quickshell startup logs to
confirm Vulkan is actually selected. If the installed Qt build cannot use
Vulkan, launch without the environment variable. This UI uses Qt Quick's
scene graph, not a custom native Vulkan renderer.
