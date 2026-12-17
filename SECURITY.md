# Security

## Target model (Phase 2 onwards)

Every tool declares a risk level. A policy engine, independent of the language
model, decides whether to run it, ask, or refuse:

| Level | Meaning | Examples | Default |
|---|---|---|---|
| 0 | Read-only | list windows, read an approved file, system info | run |
| 1 | Reversible | open an app, focus a window, create a temp file | run (`security.auto_approve_level = 1`) |
| 2 | Sensitive modification | edit files, install packages, project config | ask every time |
| 3 | Destructive / external / privileged | delete, system config, sudo, send data out | ask every time; never auto-approvable |

Rules that hold regardless of model output:
- Model output is untrusted. Tool arguments are schema-validated before anything runs.
- Approval comes only from the user (UI, keyboard or voice confirmation). Tool code and the model cannot grant it.
- Filesystem tools are confined to `security.allowed_roots`, with paths resolved and symlinks followed before the check.
- Subprocesses take argument arrays (no shell strings), have timeouts and capped output, and are logged.
- Sensitive actions are appended to `~/.local/state/nexus/audit.jsonl`.
- Logs redact tokens, API keys, bearer headers, passwords and private keys.
- No network listener is opened. The UI bridge is a Unix socket under `$XDG_RUNTIME_DIR`.
- Memory never stores secrets (Phase 5 adds a filter before storage).

## Current state and known gaps (honest)

- **Gap:** the legacy `brain/tool_agent.py` calls `close_application` with
  `confirmed=True` itself, so closing a window skips confirmation. Four tests
  covering confirmation are marked strict-xfail to record this. Phase 2's
  policy engine removes it.
- The current permission model is `safe / confirm / blocked` in `core/permissions.py`; levels 0–3 arrive in Phase 2.
- Implemented now: log redaction, the single-instance lock, `0700` permissions on NEXUS's data directories, and an app-launch allowlist in `tools/applications.py`.
