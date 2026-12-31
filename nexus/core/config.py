"""Layered, validated configuration.

Precedence (lowest → highest):
  1. Defaults declared in the dataclasses below (single source of truth).
  2. ``~/.config/nexus/config.toml`` (user file, written by the settings UI).
  3. ``NEXUS__SECTION__KEY=value`` environment variables.

Unknown keys are reported, not silently accepted; wrong types raise
:class:`ConfigError` with the offending dotted path.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import tomllib
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nexus.core.paths import PROJECT_DIR, NexusPaths, resolve_paths

log = logging.getLogger("nexus.config")

CONFIG_VERSION = 1


class ConfigError(ValueError):
    pass


# ── Sections ──────────────────────────────────────────────────────────────


@dataclass(slots=True)
class GeneralConfig:
    assistant_name: str = "NEXUS"  # change with "call yourself …" or `nexus --rename NAME`
    also_called: list[str] = field(default_factory=list)  # other names it answers to ("also answer to Jay")
    log_level: str = "INFO"
    personality: str = "default"
    check_for_updates: bool = True  # once a day: git fetch and say if a newer NEXUS exists (never installs)
    # offline: nothing leaves this machine. Web search, weather, cloud models, ElevenLabs, WhatsApp
    # and update checks are switched off; local models, local voices and the phone app keep working.
    offline: bool = False


@dataclass(slots=True)
class AIConfig:
    provider: str = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3:4b-instruct"
    # Empty = use the chat model for background jobs (memory extraction). A second
    # model on a 4 GB GPU evicts the chat model and costs a 3-6 s reload next turn.
    fast_model: str = ""
    temperature: float = 0.5
    top_p: float = 0.95
    # Room for ~34 tool schemas (~4k tokens) plus browser pages and conversation.
    # Every model call is trimmed to fit (orchestrator.fit_turn), so it never overflows.
    context_window: int = 8192
    max_output_tokens: int = 1024
    timeout_seconds: float = 120.0
    stream: bool = True
    think: bool = False
    keep_alive: str = "60m"  # stay loaded between conversations (reloading takes ~3 s)
    embed_on_cpu: bool = True  # embeddings on the CPU (~20 ms) so they never evict the chat model
    warm_up: bool = True  # load the model and prime its prompt cache at start-up
    system_prompt_extra: str = ""
    # Optional cloud (or LAN) models, off unless you add one. Each table is a provider:
    #   [ai.cloud.moonshot]  kind = "openai", models = ["kimi-k3"], price_in = 3, price_out = 15
    # with its key in ~/.config/nexus/secrets/moonshot.key. Refer to its models as "moonshot/kimi-k3".
    cloud: dict[str, dict[str, Any]] = field(default_factory=dict)
    cloud_monthly_limit_usd: float = 5.0  # cloud calls stop once this month's spending reaches it (-1 = no limit)
    agent_model: str = ""  # model for agent mode ("" = the chat model); e.g. "moonshot/kimi-k3"
    heavy_model: str = ""  # model for heavy jobs (coding, long documents); "" = the chat model


@dataclass(slots=True)
class WakewordConfig:
    enabled: bool = True
    # "keyword": VAD + whisper spots the word "NEXUS" (no custom model needed).
    # "openwakeword": a dedicated openWakeWord model (model_path).
    engine: str = "keyword"
    keyword: str = "nexus"
    aliases: list[str] = field(default_factory=lambda: ["nexis", "nexxus", "next us", "nexes", "nexa", "lexus"])
    model_path: str = "package:hey_jarvis_v0.1.onnx"
    threshold: float = 0.5


@dataclass(slots=True)
class STTConfig:
    # phonon: Fermion Research's Phonon 2.5 (offline, CPU, more accurate; nexus --setup-phonon installs it)
    # whisper: whisper.cpp. "auto" uses Phonon when it's installed, whisper.cpp otherwise (and as fallback).
    engine: str = "auto"
    phonon_model: str = "phonon-2.5-en"  # phonon-2.5 for 25 languages
    phonon_bin: str = "~/.local/share/nexus/phonon/.venv/bin/fermion"
    phonon_threads: int = 6
    executable: str = "~/whisper.cpp/build/bin/whisper-cli"
    model_path: str = "~/whisper.cpp/models/ggml-base.en.bin"
    language: str = "en"
    threads: int = 6
    timeout_seconds: float = 60.0


@dataclass(slots=True)
class TTSConfig:
    enabled: bool = True
    # kokoro: natural neural voice (~0.5 s for a short sentence on the CPU).
    # piper: older, robotic but instant. Kokoro falls back to Piper if its files are missing.
    engine: str = "kokoro"
    kokoro_model: str = "~/.local/share/nexus/voices/kokoro/kokoro-v1.0.onnx"
    kokoro_voices: str = "~/.local/share/nexus/voices/kokoro/voices-v1.0.bin"
    # British: bm_george bm_lewis bm_daniel bm_fable bf_emma bf_isabella bf_alice bf_lily
    # American: am_michael am_adam am_onyx af_heart af_bella … (lang follows the prefix)
    kokoro_voice: str = "bm_george"
    kokoro_threads: int = 6  # CPU threads for Kokoro and Supertonic
    # supertonic: Supertonic 3, expressive (real <laugh>/<sigh>), 44.1 kHz. Voices F1–F5, M1–M5.
    supertonic_voice: str = "F2"
    # kitten: Kitten TTS 2 Mini (Apache-2.0, CPU, 24 kHz), voices blendable like Kokoro
    kitten_voice: str = "danny*0.5+serena*0.5"
    kitten_dir: str = "~/.local/share/nexus/voices/kitten-tts-2-mini"
    # elevenlabs: OPTIONAL cloud voice. Spoken replies are sent to ElevenLabs. The API key is read
    # from the keyring (secret-tool lookup service nexus account elevenlabs) or $ELEVENLABS_API_KEY,
    # never from this file. Falls back to local_fallback when offline, out of credits or on errors.
    elevenlabs_voice_id: str = ""
    elevenlabs_model: str = "eleven_v3"  # v3 acts out [shy], [giggles], [sighs]…
    local_fallback: str = "kitten"
    elevenlabs_monthly_chars: int = 10000  # your plan's characters/month (used when the key can't read usage)
    elevenlabs_reserve_chars: int = 300  # switch to the local voice when fewer than this are left
    voice_path: str = "~/.local/share/nexus/voices/en_GB-alan-medium.onnx"
    speed: float = 1.0
    # Kokoro only: shift pitch (and the voice's resonance with it) in semitones, keeping the
    # pace. Positive values sound lighter/smaller, e.g. 2.5; negative sounds bigger.
    pitch: float = 0.0
    effect: str = ""  # voice effect on every sentence: "" | radio | reverb | jarvis | helmet (any engine)
    volume: float = 1.0


@dataclass(slots=True)
class AudioConfig:
    input_device: str = ""
    output_device: str = ""
    vad_sensitivity: float = 0.5
    max_utterance_seconds: float = 15.0
    end_silence_seconds: float = 0.6
    # Stop NEXUS hearing itself: PipeWire's WebRTC echo canceller (only while voice runs;
    # default devices untouched) plus a playback-aware gate. Off: only the gate is used.
    echo_cancel: bool = True


@dataclass(slots=True)
class VoiceConfig:
    enabled: bool = True
    followup_seconds: float = 12.0  # keep talking without the wake word for this long after a reply
    max_spoken_sentences: int = 3  # spoken replies stop after this many (0 = no cap); "explain…" lifts it
    # Before answering a spoken request, the local model fixes misheard names ("under tail" →
    # Undertale). Runs on this machine, about 0.4 s; nothing is sent anywhere.
    fix_mishearings: bool = True
    # Speech through a blocked nose: m sounds like b, n like d ("lock by cobputer"). NEXUS swaps
    # them back, accepts "Dexus" as the wake word and tells the model (voice/nasal.py).
    blocked_nose: bool = False
    ack: str = "chime"  # after a bare "Nexus": chime (instant) | voice (a short spoken "Yeah?") | none
    barge_in: bool = True
    # While it's talking, any clear sentence of yours (3+ words, not its own echo)
    # cuts it off and becomes the next request. False: only "Nexus …" or "stop" does.
    barge_in_any_speech: bool = True
    wakeword: WakewordConfig = field(default_factory=WakewordConfig)
    stt: STTConfig = field(default_factory=STTConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)


@dataclass(slots=True)
class MemoryConfig:
    enabled: bool = True
    auto_create: bool = True
    history_messages: int = 24
    retrieval_limit: int = 6
    importance_threshold: float = 0.5
    embedding_model: str = ""
    library_passages: int = 4          # passages from the Memory library added to a request (0 = off)
    describe_images: bool = True       # describe uploaded images with the local vision model (OCR always runs)


@dataclass(slots=True)
class SecurityConfig:
    # Directories tools may read/write. "~" expands at use time.
    allowed_roots: list[str] = field(default_factory=lambda: ["~"])
    # Highest risk level that runs without asking (0 = read-only).
    auto_approve_level: int = 1
    # Kinds of action that always ask, whatever the level, overrides or a routine's pre-approval:
    # delete, send, spend, install, password, system, privileged, firewall, users, disk
    always_ask: list[str] = field(default_factory=lambda: [
        "delete", "send", "spend", "install", "password", "system", "privileged", "firewall", "users", "disk"])
    command_timeout_seconds: float = 30.0
    max_output_bytes: int = 64_000
    approval_timeout_seconds: float = 120.0
    # Per-tool policy: "allow" (levels 0-2 only), "ask" or "deny".
    tool_overrides: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class ToolsConfig:
    disabled: list[str] = field(default_factory=list)
    max_steps: int = 12
    web_access: bool = True
    search_engine: str = "duckduckgo"  # duckduckgo | wikipedia
    search_include_domains: list[str] = field(default_factory=list)  # only results from these sites ([] = any)
    search_exclude_domains: list[str] = field(default_factory=list)  # never results from these sites
    # Extra plugin directories (*.py defining Tool subclasses). Only trusted code.
    plugin_paths: list[str] = field(default_factory=list)


@dataclass(slots=True)
class VisionConfig:
    enabled: bool = True
    # Screen capture: "ask" every time, "allow", or "deny".
    capture_permission: str = "ask"
    model: str = ""
    ocr: bool = True
    unload_chat_model: bool = True
    # Screen-watch sessions never look while these apps are focused (window class or title words)
    observe_excluded_apps: list[str] = field(default_factory=lambda: ["keepassxc", "bitwarden", "1password", "signal"])


@dataclass(slots=True)
class BrowserConfig:
    enabled: bool = True
    # NEXUS drives its OWN Zen (separate profile), never your everyday browser: a browser
    # started with remote control tells every site it's automated (navigator.webdriver),
    # which gets you blocked by Cloudflare (chess.com) and similar bot checks.
    debugging_port: int = 9223
    executable: str = "zen-browser"
    launch_if_closed: bool = True
    own_profile: bool = True
    profile_dir: str = ""  # "" = <data dir>/browser-profile
    window_class: str = "nexus-browser"
    hidden: bool = True  # its window lives on the hidden workspace "special:nexus" (SUPER+SHIFT+B peeks)
    adblock: bool = True  # uBlock Origin in NEXUS's own profile, so songs don't start with an unskippable ad
    # songs: "auto" = mpv + yt-dlp when both are installed (YouTube cuts a remote-controlled browser
    # off after ~30 s), else the browser; "mpv" or "browser" to force one
    music_player: str = "auto"
    # {query} is replaced by the URL-encoded search terms.
    search_url: str = "https://www.google.com/search?q={query}"
    email_service: str = "gmail"
    max_page_chars: int = 5000


@dataclass(slots=True)
class NotificationsConfig:
    enabled: bool = True
    desktop: bool = True
    spoken: bool = False
    muted: bool = False
    quiet_hours_start: str = ""
    quiet_hours_end: str = ""
    min_priority: str = "low"


@dataclass(slots=True)
class ProactiveConfig:
    """NEXUS speaking up on its own. Quiet hours / mute come from [notifications]."""
    enabled: bool = True
    speak: bool = True  # false: show the card only
    max_per_hour: int = 6  # urgent ones (battery critical, reminders) don't count
    skip_when_fullscreen: bool = True  # games, films: only urgent ones get through
    # Apps (window class or title words) where NEXUS never speaks up on its own, e.g. ["obs", "zoom", "teams"].
    quiet_in_apps: list[str] = field(default_factory=lambda: ["obs", "zoom", "meet.google.com", "teams"])
    offer_commitment_reminders: bool = True  # "I'll call mum tomorrow" → "Shall I remind you…?" (nothing saved unless you say yes)
    phrase_with_model: bool = True  # say it in its own words (falls back to a template)
    battery_warn_percent: list[int] = field(default_factory=lambda: [20, 10, 5])
    disk_warn_percent: int = 92
    hot_cpu_celsius: int = 92  # warn when the CPU stays at least this hot for ~4 min
    memory_warn_percent: int = 94  # warn when this much RAM is in use
    hot_gpu_celsius: int = 87  # warn when the GPU stays at least this hot for ~4 min
    vram_warn_percent: int = 95  # warn when the GPU's memory stays this full (NEXUS's own models use ~70%)
    reminders: bool = True  # speak reminders, not just a desktop notification
    welcome_back_minutes: int = 20  # away this long → "welcome back" + what you missed (0 = off)
    # When you unlock the screen after this long away: how long, what you missed and what you
    # were doing before you left (0 = off). Also fills the line under the lock screen's clock.
    welcome_after_unlock_minutes: float = 1.0
    morning_briefing: bool = True  # first time you're around each morning
    login_hello: bool = True  # a short hello (time, weather, todos, timers) when you log in, once a day outside the morning
    break_after_minutes: int = 150  # nudge after this long at the screen without a break (0 = off)
    late_night_after: str = "01:30"  # one "it's late" nudge per night ("" = off)
    small_talk_per_day: int = 2  # occasional unprompted remark about what you're doing (0 = off)
    small_talk_gap_minutes: int = 45  # at least this long after NEXUS last said anything on its own
    small_talk_hours: str = "10:00-23:00"  # when small talk is allowed; may wrap midnight ("09:00-02:00")
    announce_messages: bool = True  # say who messaged you (chat apps' notifications)
    announce_message_text: bool = False  # also read the message itself out loud
    message_apps: list[str] = field(default_factory=lambda: [
        "discord", "vesktop", "telegram", "whatsapp", "signal", "slack", "element", "thunderbird", "kdeconnect", "teams",
    ])
    # RSS/Atom feeds whose headlines go in the briefing, e.g. ["https://feeds.bbci.co.uk/news/rss.xml"].
    # Empty = no news (nothing is fetched).
    news_feeds: list[str] = field(default_factory=list)
    news_headlines: int = 5


@dataclass(slots=True)
class CompanionConfig:
    # Where you are, for weather. Setting it is your consent to send the place name
    # (geocoding) and its coordinates (forecast) to open-meteo.com. Empty = ask.
    location: str = ""
    temperature_unit: str = "celsius"
    # Your calendars: local .ics files, or a file holding a private iCal URL (kept out
    # of this config because the URL is a credential). See CONFIGURATION.md.
    calendar_files: list[str] = field(default_factory=list)
    calendar_url_file: str = "~/.config/nexus/calendar-url"
    listen_to_notifications: bool = True  # remember desktop notifications (in memory only) for "what did I miss?"
    notification_memory: int = 200
    activity_log: bool = True  # which app you used when, for "what did I do today?" (local, 14 days)
    activity_retention_days: int = 14
    home_assistant_url: str = ""  # e.g. http://homeassistant.local:8123 ; token from NEXUS_HASS_TOKEN or the file below
    home_assistant_token_file: str = "~/.config/nexus/hass-token"
    # Discord Rich Presence ("Using NEXUS · Thinking"; never message text). Off until you paste an
    # application ID from discord.com/developers (New Application → copy "Application ID").
    discord_client_id: str = ""


@dataclass(slots=True)
class CodingConfig:
    # Small, single-file code is written locally by this model (offline).
    local_model: str = "qwen2.5-coder:3b"
    local_max_lines: int = 400  # bigger files/projects go to Claude Code
    # Real projects are handed to Claude Code in a terminal window. Your request
    # is sent to Anthropic, so NEXUS always asks first.
    claude_enabled: bool = True
    claude_command: str = "claude"
    terminal: str = "kitty"
    # Build/test commands you trust per project; they run without asking there (never sudo,
    # shells or anything the policy calls destructive). {"~/code/site" = ["npm test", "npm run build"]}
    project_commands: dict[str, list[str]] = field(default_factory=dict)


@dataclass(slots=True)
class AutomationConfig:
    enabled: bool = True
    tick_seconds: float = 15.0


@dataclass(slots=True)
class UIConfig:
    mode: str = "compact"
    always_on_top: bool = True
    opacity: float = 0.94
    position: str = "middle-left"
    margin: int = 28
    accent: str = "#0A84FF"
    start_hidden: bool = False
    graphics_api: str = "auto"
    reduce_motion: bool = False
    quickshell_mirror: bool = False  # also drive the legacy Quickshell overlay (docs/quickshell-overlay.md)
    frontend: str = "shell"  # shell (Quickshell capsule + sidebar, runs in the background) | window (old Qt window)
    shell_position: str = "top-right"  # where the capsule sits in the top strip: top-right | top-left
    adaptive_colors: bool = True  # shell accents/surfaces follow the wallpaper (falls back to `accent`)
    island: bool = True  # show NEXUS inside tide-island when it's connected (the corner capsule hides)
    desktop: str = "auto"  # auto | hyprland | kde: which desktop backend drives windows, input and screenshots
    websocket_bridge: str = "auto"  # auto (on under KDE, for the Plasma widget) | on | off; 127.0.0.1 + token only
    websocket_port: int = 47321
    hud_on_wake: bool = True  # the wake word brings up the HUD (see-through, closes itself after the reply)
    hud_boot: bool = True  # the start-up sequence when NEXUS comes online
    hud_sounds: bool = True  # small UI sounds: open, listening, done, error


@dataclass(slots=True)
class ModeConfig:
    """A personality + voice preset you can switch to ("switch to normal mode")."""
    personality: str = "default"
    engine: str = "kitten"
    supertonic_voice: str = "F1"
    kitten_voice: str = "grace"
    kokoro_voice: str = "af_heart"  # used when engine = "kokoro"
    pitch: float = 0.0
    speed: float = 1.0
    elevenlabs_voice_id: str = ""  # used when engine = "elevenlabs"; "" = keep [voice.tts]'s
    effect: str = ""  # "" | radio | reverb | jarvis | helmet


@dataclass(slots=True)
class ModesConfig:
    current: str = ""  # cute | normal ("" = neither preset applied yet)
    cute_enabled: bool = True  # false: no cute mode at all (no switching to it, no button)
    cute: ModeConfig = field(default_factory=lambda: ModeConfig(
        "femboy", "kitten", "F2", "danny*0.5+serena*0.5", "af_heart*0.6+af_bella*0.3+am_puck*0.1", 0.0, 1.05))
    # a refined, dry-witted British AI butler who calls you "Sir"; Kokoro's natural voice locally,
    # or set engine = "elevenlabs" + elevenlabs_voice_id for a cloud voice
    normal: ModeConfig = field(default_factory=lambda: ModeConfig("sophisticated", "kokoro", "F1", "danny", "af_heart", 0.0, 1.0))


@dataclass(slots=True)
class WhatsAppConfig:
    # Chat with NEXUS from your phone (Meta's WhatsApp Business Cloud API; see docs/WHATSAPP.md).
    # Secrets go in ~/.config/nexus/secrets/whatsapp_token.key and whatsapp_app_secret.key, never here.
    enabled: bool = False  # start the bot with NEXUS (or say "turn on the WhatsApp bot")
    owner_number: str = ""  # your own number with country code; nobody else is answered
    phone_number_id: str = ""  # WhatsApp → API Setup → "Phone number ID" (the test number is fine)
    app_id: str = ""  # lets NEXUS point the webhook at each new tunnel address by itself
    business_account_id: str = ""  # API Setup → "WhatsApp Business Account ID": links it to the app so messages arrive
    port: int = 8787  # local webhook port (127.0.0.1 only)
    public_url: str = ""  # your own HTTPS address instead of a Cloudflare quick tunnel


@dataclass(slots=True)
class RemoteConfig:
    # The NEXUS phone app (docs/PHONE.md): a web app you add to your iPhone's Home Screen.
    enabled: bool = False
    # tailscale: listen on 127.0.0.1 and let `tailscale serve` publish it over HTTPS inside your tailnet
    # lan: listen on lan_address with NEXUS's own certificate (no internet at all; install its CA once)
    listen: str = "tailscale"
    port: int = 8790
    lan_address: str = ""  # e.g. 192.168.1.20 for listen = "lan" (never 0.0.0.0 unless you mean it)
    allow_approvals: bool = True  # a paired phone may approve actions NEXUS asks about (each is logged)
    speak_replies: bool = True  # send NEXUS's voice to the phone for replies to voice requests


@dataclass(slots=True)
class HomelabConfig:
    # The homelab compose project (a folder with compose.yaml and the ./homelab script): NEXUS
    # reads its status and logs, and always asks before restarting or updating an app.
    dir: str = "~/homelab"


@dataclass(slots=True)
class AwayConfig:
    # Away mode: low-power, screen dimmed and locked, NEXUS and agents still running for the phone app.
    power_profile: str = "power-saver"  # powerprofilesctl profile while away ("" leaves it alone)
    screen_off: bool = True  # false: leave the screen exactly as it is
    # "dim": the Away screen stays up with the backlight turned right down (dim_percent);
    # "off": it shows for 30 s after the last key press, then the screen goes off
    screen: str = "dim"
    dim_percent: int = 15
    lock: bool = True
    keep_awake: bool = True  # block sleep (and lid-close sleep) while away, so the phone can reach it
    stop_listening: bool = True  # mic and speech engines off while away (the phone still talks)
    unload_models: bool = True  # unload the model between requests so the GPU can power down
    min_battery: int = 20  # on battery below this, running agents pause and the phone is told
    dim_keyboard: bool = True
    close_browser: bool = True  # quit NEXUS's own background browser while away (not while music plays)
    styled_lock: bool = True  # Hyprland: NEXUS's own lightweight Away screen instead of your usual lock screen


@dataclass(slots=True)
class McpConfig:
    enabled: bool = True
    # [mcp.servers.<name>]: command = ["npx", "-y", "some-mcp-server"], env = {…}, cwd = "~",
    # trusted = true (required before it is started), read_only = ["tool", …] (run without asking)
    servers: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(slots=True)
class NexusConfig:
    version: int = CONFIG_VERSION
    general: GeneralConfig = field(default_factory=GeneralConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    tools: ToolsConfig = field(default_factory=ToolsConfig)
    vision: VisionConfig = field(default_factory=VisionConfig)
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    notifications: NotificationsConfig = field(default_factory=NotificationsConfig)
    automation: AutomationConfig = field(default_factory=AutomationConfig)
    coding: CodingConfig = field(default_factory=CodingConfig)
    proactive: ProactiveConfig = field(default_factory=ProactiveConfig)
    companion: CompanionConfig = field(default_factory=CompanionConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    modes: ModesConfig = field(default_factory=ModesConfig)
    mcp: McpConfig = field(default_factory=McpConfig)
    whatsapp: WhatsAppConfig = field(default_factory=WhatsAppConfig)
    remote: RemoteConfig = field(default_factory=RemoteConfig)
    away: AwayConfig = field(default_factory=AwayConfig)
    homelab: HomelabConfig = field(default_factory=HomelabConfig)

    # Not loaded from TOML; attached by load_config().
    paths: NexusPaths = field(default_factory=resolve_paths, metadata={"runtime": True})

    # Backward-compatible accessors used by the pre-existing voice code.
    @property
    def project_dir(self) -> Path:
        return PROJECT_DIR

    @property
    def log_dir(self) -> Path:
        return self.paths.log_dir

    @property
    def data_dir(self) -> Path:
        return self.paths.data_dir

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


# ── Loading ───────────────────────────────────────────────────────────────


def _is_runtime(f: dataclasses.Field) -> bool:
    return bool(f.metadata.get("runtime"))


def _to_dict(obj: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in dataclasses.fields(obj):
        if _is_runtime(f):
            continue
        value = getattr(obj, f.name)
        out[f.name] = _to_dict(value) if dataclasses.is_dataclass(value) else value
    return out


def _coerce(value: Any, hint: Any, where: str) -> Any:
    origin = typing.get_origin(hint)

    if origin in (typing.Union, types.UnionType):
        options = typing.get_args(hint)
        if value is None and type(None) in options:
            return None
        for option in options:
            if option is type(None):
                continue
            try:
                return _coerce(value, option, where)
            except ConfigError:
                continue
        raise ConfigError(f"{where}: invalid value {value!r}")

    if origin is dict:
        if not isinstance(value, dict):
            raise ConfigError(f"{where}: expected a table, got {type(value).__name__}")
        _, val_hint = typing.get_args(hint) or (str, Any)
        return {str(k): _coerce(v, val_hint, f"{where}.{k}") for k, v in value.items()}

    if origin is list:
        if not isinstance(value, list):
            raise ConfigError(f"{where}: expected a list, got {type(value).__name__}")
        (item_hint,) = typing.get_args(hint) or (Any,)
        return [_coerce(v, item_hint, f"{where}[{i}]") for i, v in enumerate(value)]

    if hint is bool:
        if isinstance(value, bool):
            return value
        raise ConfigError(f"{where}: expected true/false, got {value!r}")
    if hint is int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        raise ConfigError(f"{where}: expected an integer, got {value!r}")
    if hint is float:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        raise ConfigError(f"{where}: expected a number, got {value!r}")
    if hint is str:
        if isinstance(value, str):
            return value
        raise ConfigError(f"{where}: expected a string, got {value!r}")
    return value


def _apply(target: Any, raw: dict[str, Any], prefix: str = "") -> list[str]:
    """Merge ``raw`` into dataclass ``target`` in place; return unknown keys."""
    unknown: list[str] = []
    hints = typing.get_type_hints(type(target))
    fields = {f.name: f for f in dataclasses.fields(target) if not _is_runtime(f)}

    for key, value in raw.items():
        where = f"{prefix}{key}"
        if key not in fields:
            unknown.append(where)
            continue
        current = getattr(target, key)
        if dataclasses.is_dataclass(current):
            if not isinstance(value, dict):
                raise ConfigError(f"{where}: expected a table")
            unknown.extend(_apply(current, value, f"{where}."))
        else:
            setattr(target, key, _coerce(value, hints[key], where))
    return unknown


def _env_overrides(environ: typing.Mapping[str, str]) -> dict[str, Any]:
    """Turn ``NEXUS__AI__MODEL=llama3.2:3b`` into ``{"ai": {"model": ...}}``."""
    tree: dict[str, Any] = {}
    for name, text in environ.items():
        if not name.startswith("NEXUS__"):
            continue
        parts = [p.lower() for p in name[len("NEXUS__"):].split("__") if p]
        if not parts:
            continue
        try:
            value: Any = tomllib.loads(f"v = {text}")["v"]
        except tomllib.TOMLDecodeError:
            value = text  # bare strings need no quoting
        node = tree
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    return tree


def _validate(config: NexusConfig) -> None:
    ai = config.ai
    if not 0.0 <= ai.temperature <= 2.0:
        raise ConfigError("ai.temperature must be between 0 and 2")
    if not 0.0 < ai.top_p <= 1.0:
        raise ConfigError("ai.top_p must be in (0, 1]")
    if ai.context_window < 512 or ai.max_output_tokens < 1:
        raise ConfigError("ai.context_window must be ≥ 512 and max_output_tokens ≥ 1")
    ww = config.voice.wakeword
    if not 0.0 <= ww.threshold <= 1.0:
        raise ConfigError("voice.wakeword.threshold must be between 0 and 1")
    if not 0 <= config.security.auto_approve_level <= 3:
        raise ConfigError("security.auto_approve_level must be 0–3")
    for tool, mode in config.security.tool_overrides.items():
        if mode not in {"allow", "ask", "deny"}:
            raise ConfigError(f"security.tool_overrides.{tool} must be allow, ask or deny")
    if config.vision.capture_permission not in {"ask", "allow", "deny"}:
        raise ConfigError("vision.capture_permission must be ask, allow or deny")
    if config.ui.mode not in {"compact", "expanded", "floating"}:
        raise ConfigError("ui.mode must be compact, expanded or floating")
    if config.voice.tts.engine not in {"elevenlabs", "kitten", "supertonic", "kokoro", "piper"}:
        raise ConfigError("voice.tts.engine must be elevenlabs, kitten, supertonic, kokoro or piper")
    if config.voice.ack not in {"chime", "voice", "none"}:
        raise ConfigError("voice.ack must be chime, voice or none")
    if config.ui.frontend not in {"shell", "window"}:
        raise ConfigError("ui.frontend must be shell or window")
    if config.ui.shell_position not in {"top-right", "top-left"}:
        raise ConfigError("ui.shell_position must be top-right or top-left")
    if config.ui.graphics_api not in {"auto", "vulkan", "opengl", "software"}:
        raise ConfigError("ui.graphics_api must be auto, vulkan, opengl or software")
    if not 0.2 <= config.ui.opacity <= 1.0:
        raise ConfigError("ui.opacity must be between 0.2 and 1")
    if config.notifications.min_priority not in {"low", "normal", "high", "critical"}:
        raise ConfigError("notifications.min_priority must be low, normal, high or critical")
    for key in ("quiet_hours_start", "quiet_hours_end"):
        value = getattr(config.notifications, key)
        if value and not __import__("re").fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
            raise ConfigError(f"notifications.{key} must be HH:MM")
    b = config.browser
    if not 1024 <= b.debugging_port <= 65535:
        raise ConfigError("browser.debugging_port must be between 1024 and 65535")
    if "{query}" not in b.search_url or not b.search_url.startswith(("https://", "http://")):
        raise ConfigError("browser.search_url must be an http(s) URL containing {query}")
    if b.email_service not in {"gmail", "outlook", "mailto"}:
        raise ConfigError("browser.email_service must be gmail, outlook or mailto")
    if not 500 <= b.max_page_chars <= 50000:
        raise ConfigError("browser.max_page_chars must be between 500 and 50000")
    if config.tools.max_steps < 1:
        raise ConfigError("tools.max_steps must be at least 1")
    if config.voice.wakeword.engine not in {"keyword", "openwakeword"}:
        raise ConfigError("voice.wakeword.engine must be keyword or openwakeword")
    if config.general.log_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        raise ConfigError("general.log_level must be DEBUG, INFO, WARNING or ERROR")


def _migrate(raw: dict[str, Any]) -> dict[str, Any]:
    """Upgrade older config files. Version 1 is the first versioned format."""
    version = raw.get("version", CONFIG_VERSION)
    if not isinstance(version, int) or version > CONFIG_VERSION:
        raise ConfigError(
            f"config version {version!r} is newer than this NEXUS ({CONFIG_VERSION})"
        )
    raw["version"] = CONFIG_VERSION
    return raw


def load_config(
    path: Path | None = None,
    *,
    environ: typing.Mapping[str, str] | None = None,
) -> NexusConfig:
    paths = resolve_paths()
    config = NexusConfig(paths=paths)
    config_file = path or paths.config_file

    if config_file.is_file():
        try:
            with config_file.open("rb") as stream:
                raw = tomllib.load(stream)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{config_file}: {exc}") from exc
        for key in _apply(config, _migrate(raw)):
            log.warning("Unknown config key ignored: %s (%s)", key, config_file)

    env = _env_overrides(os.environ if environ is None else environ)
    for key in _apply(config, env):
        log.warning("Unknown config override ignored: NEXUS__%s", key.replace(".", "__").upper())

    _validate(config)
    return config


def save_user_settings(updates: dict[str, Any], path: Path | None = None) -> NexusConfig:
    """Merge ``updates`` into the user config file and return the new config.

    Validates before writing, so an invalid setting never reaches disk.
    """
    import tomli_w

    config_file = path or resolve_paths().config_file
    existing: dict[str, Any] = {}
    if config_file.is_file():
        with config_file.open("rb") as stream:
            existing = tomllib.load(stream)

    def merge(base: dict[str, Any], new: dict[str, Any]) -> None:
        for key, value in new.items():
            if isinstance(value, dict) and isinstance(base.get(key), dict):
                merge(base[key], value)
            else:
                base[key] = value

    merge(existing, updates)
    existing["version"] = CONFIG_VERSION

    probe = NexusConfig()
    unknown = _apply(probe, existing)
    if unknown:
        raise ConfigError(f"Unknown setting(s): {', '.join(unknown)}")
    _validate(probe)

    config_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = config_file.with_suffix(".toml.tmp")
    tmp.write_text(tomli_w.dumps(existing), encoding="utf-8")
    tmp.replace(config_file)
    return load_config(config_file)


def dump_defaults() -> str:
    import tomli_w

    return tomli_w.dumps(NexusConfig().to_dict())
