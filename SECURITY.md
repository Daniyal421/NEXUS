# Security

NEXUS can act on your computer, so the rule is simple: **the language model
proposes; code decides.** Permissions are enforced by `security/policy.py` and
`tools/executor.py`, independently of anything the model says.

## Risk levels

| Level | Meaning | Examples | Default |
|---|---|---|---|
| 0 | Read-only | list windows, read a file, disk usage, `git status` | runs |
| 1 | Reversible | open an app, focus a window, create a *new* file, set volume | runs (`auto_approve_level = 1`) |
| 2 | Changes your session or files | close a window, edit/move a file, type keys, web requests, routines | asks every time |
| 3 | Destructive, privileged or external | delete (to trash), `sudo`, `pacman -S`, shells, `git push`, reading key files | **always asks; cannot be auto-approved or put in a routine** |

How a call is decided:
1. Arguments are validated against the tool's schema. Invalid calls never run.
2. The tool assesses the *specific* call and may raise its level, never lower
   it. For example, `run_command("ls")` is level 0, but `run_command("rm -r x")`
   is level 3.
3. Policy: a disabled tool or a `deny` override is refused. Level 3 asks. Up to
   `auto_approve_level` runs. Otherwise it asks.
4. Approval comes only from you: the approval card (Allow/Deny,
   Enter/Esc), the terminal prompt, or a spoken "yes"/"no". If nobody answers
   within `approval_timeout_seconds`, the action is denied. The model cannot
   approve anything, and a reply claiming an action that no tool performed is
   withdrawn.
5. It runs with a timeout and an output cap. The outcome is audited.

## Specific protections

- **Commands:** no shell. Commands are parsed with `shlex`; `; & | < >`, `$(…)`
  and backticks are rejected. Shell interpreters, `find -delete/-exec`,
  privileged commands and package managers are level 3. Child processes get a
  clean environment with secret-looking variables removed, and the whole
  process group is killed on timeout or cancel.
- **Files:** all paths are resolved (symlinks followed) and must sit under
  `security.allowed_roots`. Sensitive files (`.ssh`, `.gnupg`, keyrings,
  browser profiles, `*.pem`, `*.key(s)`, `.env`, `token.txt`, `.netrc`, …):
  reading them is level 3 and writing them is always refused. Deletion moves to
  the trash (`gio trash`) and refuses root and home directories. `edit_file`
  keeps a backup in `~/.cache/nexus/backups`.
- **Web:** only http/https. Requests to private, loopback and link-local
  addresses are refused, including after redirects. Can be turned off
  (`tools.web_access = false`).
- **Browser:** NEXUS controls Zen through WebDriver BiDi on 127.0.0.1 only.
  Zen rejects connections from web pages (it checks the Origin header) and
  allows a single session, which NEXUS holds. Other programs running as you
  could connect while NEXUS isn't, just as they could read your profile.
  NEXUS's page scripts run in an isolated sandbox that pages cannot see. Risk
  is judged on the live page, not on what the model says:
  - Before a click, the target element is resolved and its label checked.
    "Send", "Buy", "Pay", "Post", "Delete", "Subscribe" and similar are level 3.
    "Download", "Save", "Sign out", "Like" and similar are level 2.
  - The click happens only if the element is still the one that was assessed.
  - Password fields are never typed into.
  - Enter on mail and chat sites is level 3.
  - Reading or clicking on banking, payment or password-manager pages needs approval.
  - `draft_email` only opens a draft. `send_email` is level 3, and its approval
    shows the real recipients and subject read from the draft.
  - The Zen profile directory is treated as sensitive (cookies, logins).
- **Keyboard and mouse:** typing text that contains Enter, or pressing Enter,
  in a terminal counts as running a command (level 3). Elsewhere it is level 2.
  SUPER shortcuts are level 2. `click_on_screen` takes a screenshot under the
  normal capture rules, and labels like "Send" or "Delete" make it level 3.
  When the focused window can't be checked, these keep their cautious static
  level. Tools that need the live check refuse to act without it.
- **Screen:** captures happen only on request (`vision.capture_permission =
  ask` by default). Screenshots are temporary files, deleted after analysis;
  saving one needs `save_screenshot`. If the focused window looks like a
  password manager, banking, login or private-browsing window, capture needs a
  separate level-3 approval, even with `capture_permission = "allow"`. It is
  refused outright when nobody is present (routines).
- **Memory:** text that looks like a password, token, private key or
  high-entropy secret is refused before storage. All memories can be viewed,
  edited, exported and deleted from the Memory page.
- **Automation:** routines are validated. They cannot contain level 3 tools or
  tools that create or modify routines, so no persistence can be created
  silently. They run only tools listed in their own definition; anything
  needing approval during an unattended run is denied.
- **Local control:** a Unix socket at `$XDG_RUNTIME_DIR/nexus/control.sock`
  (directory 0700, socket 0600). The peer's uid is checked with `SO_PEERCRED`.
  No TCP listener exists. whisper-server binds to 127.0.0.1 only.
- **Data at rest:** the database and audit log are mode 600 and NEXUS
  directories are 0700. Logs and the audit log redact tokens, keys, bearer
  headers and passwords.
- **Startup:** NEXUS never installs packages or changes system configuration.
  `nexus --install-service` writes only a *user* unit, shows it first, and asks.

## Audit log

`~/.local/state/nexus/audit.jsonl` has one JSON object per line. It records:
- every denied call;
- every approval request with its answer, including cancelled ones;
- every executed action at level 1 or above;
- every failure.

The last 30 entries are shown on the Diagnostics page.

## Known limits

- The approval card shows the exact call (`close_window(window='…')`), but
  judging it is up to you. Prefer **Deny** when unsure; the model will report it
  could not proceed.
- `allowed_roots = ["~"]` is broad. Narrow it, e.g. to `["~/Documents",
  "~/NEXUS"]`, if you want tools confined to project folders.
- Plugins (`tools.plugin_paths`, the `nexus.tools` entry point) run as normal
  Python with your privileges. Install only plugins you trust. Their tool calls
  still go through the policy engine.
