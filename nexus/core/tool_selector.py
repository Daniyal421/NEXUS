"""Chooses which tool schemas to send for a request.

Sending all ~60 schemas costs ~6k tokens per call, which a small local model
handles poorly. A compact core set is always offered; other categories are
added when the request (or the previous turn) is about them.
"""

from __future__ import annotations

import re
from collections import deque

CORE = {
    "open_application", "list_windows", "focus_window", "close_window", "get_active_window",
    "list_directory", "search_files", "read_file", "open_path", "open_url",
    "run_command", "remember", "search_memory", "update_plan", "get_datetime",
}

CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "desktop": ("window", "workspace", "focus", "move", "fullscreen", "float", "tile", "minimi", "pin", "shortcut",
                "type ", "press", "cursor", "mouse", "click", "app", "application", "launch", "open", "close", "button", "menu"),
    "filesystem": ("file", "folder", "directory", "dir ", "path", "create", "write", "edit", "rename", "move", "delete",
                   "remove", "trash", "search", "find", "grep", "contain", "~/", "/home", ".py", ".txt", ".md"),
    "system": ("brightness", "brighter", "dimmer", "dim ", "screen", "keyboard light", "backlight", "night light", "night mode",
               "whatsapp", "whatsapp bot", "call", "discord call", "zoom", "bluetooth", "headphones", "earbuds", "airdopes", "speaker", "connect", "disconnect", "wi-fi", "wifi", "network",
               "lock", "suspend", "sleep", "hibernate", "reboot", "restart", "shut down", "shutdown", "power off",
               "phone", "ring my", "find my", "text ", "sms", "send to my phone", "light", "lights", "lamp", "fan", "home assistant",
               "system", "cpu", "memory usage", "ram", "disk", "storage", "space", "process", "network", "wifi", "internet",
               "ip ", "battery", "volume", "sound", "mute", "music", "song", "pause", "play", "skip", "next track",
               "uptime", "gpu", "vram", "temperature", "wait", "mic", "microphone", "can you hear",
               "laptop", "computer", "overheat", "running hot", "slow", "laggy", "lagging", "health", "my texts", "texted"),
    "terminal": ("run", "command", "terminal", "execute", "shell", "install", "package", "log", "journal", "systemctl", "service"),
    "development": ("project", "repo", "git", "commit", "branch", "test", "dependenc", "build", "code", "coding", "python", "node", "rust", "bug", "error", "fix",
                    "script", "program", "function", "claude", "app that", "website", "refactor", "implement", "bash", "javascript",
                    "typescript", "lua", "qml", "html", "debug", "compile"),
    "research": ("search the web", "web", "google", "look up", "online", "internet", "news", "website", "url", "http", "article", "research", "latest", "wikipedia", "page"),
    "memory": ("remember", "forget", "recall", "memory", "memories", "my files", "my notes", "my documents", "uploaded", "library", "according to", "know about me", "my preference", "last time", "previous"),
    "vision": ("where do i click", "where is the", "which button", "screen", "see", "look", "tell me when", "watch for", "keep an eye", "visible", "what's on", "whats on", "screenshot", "error on", "button", "image", "picture", "photo", "png", "jpg", "ocr", "read the text", "this page", "explain this"),
    "media": ("clip", "clipping", "replay", "record", "screenshot", "audio", "transcribe", "recording", "mp3", "wav"),
    "automation": ("routine", "automat", "every ", "schedule", "remind", "reminder", "when i ", "whenever", "each morning", "every morning", "daily", "timer", "in an hour", "minutes", "later", "focus mode"),
    "notifications": ("be quiet", "shush", "shut up", "so quiet", "why quiet", "interrupt", "stop talking", "talk again", "speak up", "on your own", "unprompted", "chatty", "notif", "notify", "alert", "mute", "do not disturb", "dnd", "quiet", "focus mode"),
    "browser": ("tab!", "tabs!", "browser", "zen", "website", "site", "web page", "webpage", "page", "youtube", "video",
                "watch", "gmail", "email", "e-mail", "mail", "inbox", "draft", "compose", "click", "link", "button",
                "scroll", "go back", "reload", "refresh", "sign in", "log in", "form", "fill", "search for", "google",
                ".com", ".org", ".net", ".io", ".co", "http", "reddit", "github", "wikipedia", "amazon", "netflix", "spotify",
                "play ", "song", "music", "article", "read this", "this page", "summarise", "summarize",
                "queue", "skip", "pause", "resume", "playing", "next song", "like this", "similar"),
    "companion": ("brief", "briefing", "morning", "news", "headline", "headlines", "my day", "catch me up", "what did i miss", "missed", "weather", "rain",
                  "temperature", "forecast", "cold", "hot outside", "umbrella", "calendar", "meeting", "schedule", "agenda",
                  "today", "tomorrow", "notification", "messages", "message", "anyone", "did i do", "worked on", "how long",
                  "tell me when", "let me know when", "when it's done", "when its done", "finishes", "finished", "download",
                  "clipboard", "copied", "i copied", "paste", "copy", "i live", "my city", "location"),
    "productivity": ("timer", "countdown", "stopwatch", "time left", "how long left", "ring", "alarm", "pomodoro",
                     "focus", "concentrate", "deep work", "to-do", "todo", "to do", "task list", "my tasks", "tick off",
                     "add ", "table", "chart", "graph", "quiz", "compare", "calculate", "calculator", "math", "maths", "how much is",
                     "plus", "minus", "times", "divided", "percent", "%", "sqrt", "square root", "power of", "convert",
                     "voice effect", "effect", "reverb", "radio voice", "in miles", "in km", "in kg", "in pounds", "celsius", "fahrenheit", "how many", "credits", "elevenlabs", "cloud", "spent", "spending", "kimi", "openrouter",
                     "mic", "microphone", "can you hear", "+", "*", "^", " x ", "÷", "×"),
    "games": ("chess", "fen", "stockfish", "game", "games", "gaming", "steam", "minecraft", "roblox", "smash", "eden", "emulator", "switch game",
              "modpack", "launch", "boot up", "fire up", "play "),
    "planning": ("agent", "in the background", "work on", "and then", "then ", "after that", "step", "plan", "check", "fix", "all my", "every"),
}


# Keywords match at a word start ("app" ≠ "happy", but "automat" matches "automation");
# a trailing "!" means the whole word only ("tab!" ≠ "table").
def _kw(w: str) -> str:
    w = w.strip()
    whole = w.endswith("!")
    w = w.rstrip("!")
    return (r"(?<![\w])" if w[:1].isalnum() else "") + re.escape(w) + (r"(?![\w])" if whole else "")


_PATTERNS = {c: re.compile("|".join(_kw(w) for w in words)) for c, words in CATEGORY_KEYWORDS.items()}


# "write a script that…", "build me an app", "code a function", "use claude": the
# coding tools do the writing, so the generic file writers are withheld (the chat
# model otherwise writes the code itself, badly, with create_file).
CODING_INTENT = re.compile(
    r"\b(write|make|create|code|build|generate|program|implement|fix|debug|refactor)\b.{0,60}?"
    r"\b(script|program|function|app|application|code|tool|bot|website|web ?app|game|cli|class|module|tests?|bug)\b"
    r"|\buse claude\b|\bclaude code\b|\bwith claude\b|\bcode (?:me|up)\b",
    re.I | re.S,
)
WITHHELD_WHEN_CODING = {
    "create_file", "edit_file", "make_directory",  # the coding tools write files
    # browsing first made the small model talk itself out of it ("the folder is empty")
    "list_directory", "search_files", "find_projects",
}


class ToolSelector:
    def __init__(self, max_tools: int = 34) -> None:
        self.max_tools = max_tools
        self._recent: deque[set[str]] = deque(maxlen=2)

    def categories_for(self, text: str, *, include_recent: bool = True) -> set[str]:
        t = f" {text.casefold()} "
        cats = {c for c, pattern in _PATTERNS.items() if pattern.search(t)}
        if len(re.findall(r"\b(and|then|also)\b", t)) >= 2 or len(t) > 160:
            cats.add("planning")
        if include_recent:
            for recent in self._recent:
                cats |= recent
        return cats

    def select(self, text: str, tools: list) -> list:
        cats = self.categories_for(text)
        coding = bool(CODING_INTENT.search(text))
        if coding:
            cats.add("development")
        words = set(re.findall(r"[a-z0-9]+", text.casefold()))
        named = {t.name for t in tools if words & set(getattr(t, "keywords", ()))}  # the request names this tool's subject
        chosen = [t for t in tools if (t.name in CORE or t.category in cats or t.name in named)
                  and not (coding and t.name in WITHHELD_WHEN_CODING)]
        if len(chosen) > self.max_tools:
            # Keep core and directly named tools, then the categories the request matches most strongly.
            t_low = f" {text.casefold()} "
            strength = {c: len(_PATTERNS[c].findall(t_low)) if c in _PATTERNS else 0 for c in cats}
            core = [t for t in chosen if t.name in CORE or t.name in named]
            rest = sorted((t for t in chosen if t.name not in CORE and t.name not in named), key=lambda t: -strength.get(t.category, 0))
            chosen = core + rest[: self.max_tools - len(core)]
        # The model's template puts the tool list near the top of the prompt, so its order decides
        # how much of the previous turn's prompt Ollama can reuse: the tools offered every turn go
        # first, in a fixed order, and the per-request ones after them, also in a fixed order.
        order = {t.name: i for i, t in enumerate(tools)}
        return sorted(chosen, key=lambda t: (t.name not in CORE, order.get(t.name, 0)))

    def record(self, used_tools: list, all_tools: list) -> None:
        by_name = {t.name: t.category for t in all_tools}
        cats = {by_name[name] for name in used_tools if name in by_name}
        self._recent.append(cats)
