"""Everything you can say or type to NEXUS, grouped for humans.

Single source for the sidebar's Commands tab (``shell/commands.json``) and
``docs/COMMANDS.md``. Regenerate both with ``python -m nexus.ui.commands_catalog``.
``tools`` names the tools a phrase relies on; a test checks they exist.
These are examples, not a fixed grammar: any wording with the same meaning works,
and steps can be chained ("…, then …").
"""

from __future__ import annotations

import json
from pathlib import Path

# (say, what happens, tools used, needs-OK note)
Item = tuple[str, str, list[str], str]

CATALOG: list[dict] = [
    {
        "section": "Talking to NEXUS",
        "icon": "\uf130",
        "items": [
            ("Nexus", "Wakes it up; the capsule says Listening. Then say your request.", [], ""),
            ("Nexus, what time is it?", "Wake word and request in one breath.", ["get_datetime"], ""),
            ("stop  /  cancel  /  never mind", "Stops speech and the current request (completed steps are kept).", [], ""),
            ("yes  /  no", "Answers an “Allow this?” question out loud.", [], ""),
            ("stop listening  /  mute yourself  /  turn off the mic", "Closes the microphone until you turn it back on: the mic button in the panel header, or `quickshell ipc -p ~/NEXUS/nexus/ui/shell call nexus toggleMic` (bind it to a key). The capsule shows a red mic while it's off.", [], ""),
            ("normal mode  /  cute mode  /  switch back to normal", "Swaps personality and voice together: cute (playful, petite voice) or normal (plain). Also the ♥/person button in the panel header, or `quickshell ipc -p ~/NEXUS/nexus/ui/shell call nexus toggleMode`.", ["set_assistant_mode"], ""),
            ("(talk over it)", "While it's speaking, just say your next thing (a full sentence, not “mm” or “okay”): it stops and answers that instead.", [], ""),
            ("(just keep talking)", "For 12 seconds after a reply it still listens for a follow-up — no wake word needed.", [], ""),
        ],
    },
    {
        "section": "Your day",
        "icon": "\uf185",
        "items": [
            ("morning  /  brief me  /  catch me up", "Weather, calendar, reminders, unread Gmail, missed notifications, unfinished tasks.", ["daily_briefing"], ""),
            ("what's the news?  /  any headlines?", "Headlines from the news feeds you chose (proactive.news_feeds); they're also in the morning briefing.", ["news_headlines"], ""),
            ("what's the weather?  /  will it rain tomorrow?", "Open-Meteo forecast for your saved city (no account).", ["get_weather"], "Asks first for a city that isn't your saved one"),
            ("I live in Pune", "Saves your city for weather and briefings.", ["set_location"], ""),
            ("what's on my calendar tomorrow?", "Reads your calendar (set up an iCal link first, see CONFIGURATION.md).", ["get_calendar"], ""),
            ("what did I miss?  /  any messages?", "Notifications that came in (kept in memory only, codes and secrets hidden).", ["missed_notifications"], ""),
            ("what did I do today?  /  how long was I on Discord?", "Apps and time from the local activity log.", ["activity_recap"], ""),
            ("tell me when the yay update finishes", "Watches a program or download and says so when it's done.", ["watch_job"], ""),
            ("summarise what I copied  /  copy that link", "Reads or sets the clipboard (refuses passwords and keys).", ["get_clipboard", "set_clipboard"], ""),
        ],
    },
    {
        "section": "When NEXUS speaks up on its own",
        "icon": "\uf0a1",
        "items": [
            ("(it says) Morning. It's 14 degrees…", "A briefing the first time you're around each morning.", [], ""),
            ("(it says) Hey, it's 4 pm, 28 degrees, two to-dos left…", "A short hello when you log in (once a day, outside the morning).", [], ""),
            ("(it says) Welcome back, Sam messaged…", "After you've been away 20+ minutes, with what you missed.", [], ""),
            ("(it says) Battery's at 10%  /  Standup in 10 minutes", "Battery, disk, CPU/GPU heat, full RAM or GPU memory, reminders, calendar, finished jobs, who messaged you, breaks, late nights and the odd remark. Never during fullscreen games or films unless urgent.", [], ""),
            ("be quiet for an hour  /  shush till 6", "Only urgent things (reminders, battery) for that long.", ["proactive_control"], ""),
            ("stop talking on your own  /  you can talk again", "Turns unprompted speech off or back on.", ["proactive_control"], ""),
            ("(after it speaks, just answer)", "The follow-up window opens, so you can reply without the wake word.", [], ""),
        ],
    },
    {
        "section": "Games",
        "icon": "\uf11b",
        "items": [
            ("launch smash  /  play minecraft horrorland  /  start roblox", "Starts installed games by short name or initials: Steam, Switch games in Eden, Minecraft (Prism) instances and other games.", ["launch_game"], ""),
            ("start clipping  /  clip that  /  stop clipping", "Keeps the last 30 s of the screen in memory and saves it to ~/Videos/NEXUS clips on request (needs gpu-screen-recorder). Asks before starting.", ["clip"], "asks"),
            ("analyse this chess position: <FEN>  /  what's the best move after e2e4 e7e5?", "Stockfish analysis for study and finished games (needs stockfish installed). Never helps in a game being played online.", ["analyse_chess"], ""),
            ("what games do I have?", "Lists them.", ["list_games"], ""),
        ],
    },
    {
        "section": "Browser (NEXUS's own hidden Zen, SUPER+SHIFT+B to peek)",
        "icon": "\uf0ac",
        "items": [
            ("open youtube.com", "Opens a site in a new Zen tab.", ["open_url"], ""),
            ("what tabs do I have open?", "Lists your tabs.", ["browser_list_tabs"], ""),
            ("switch to the GitHub tab", "Finds a tab by title or site and brings Zen forward.", ["browser_switch_tab"], ""),
            ("close this tab  /  close the Reddit tab", "Closes a tab (Ctrl+Shift+T brings it back).", ["browser_close_tab"], ""),
            ("what's on this page?  /  summarise this article", "Reads the current tab.", ["browser_read_page"], "Asks first on banking / login pages"),
            ("click Sign in  /  click the second result", "Clicks a link or button by its text or number.", ["browser_read_page", "browser_click"], "Asks for buttons like Buy, Send, Delete, Submit"),
            ("type 'cheap flights to Rome' in the search box and press Enter", "Fills a field on the page.", ["browser_type"], "Asks before submitting forms or chat messages"),
            ("scroll down  /  go to the top", "Scrolls the page.", ["browser_scroll"], ""),
            ("go back  /  reload the page", "History navigation.", ["browser_navigate"], ""),
            ("press Escape  /  press k to pause", "Sends a key to the page.", ["browser_press_key"], ""),
            ("search for best mechanical keyboards 2026", "Web search in Zen.", ["browser_search"], ""),
            ("search Wikipedia / GitHub / Reddit / Amazon / Maps for …", "Searches inside a site.", ["browser_search"], ""),
        ],
    },
    {
        "section": "YouTube & media",
        "icon": "\uf16a",
        "items": [
            ("play megalovania  /  play blinding lights by the weeknd", "Finds a looped or 1-hour version on YouTube and plays it on repeat. Misheard names are fixed (\u201cunder tail\u201d \u2192 Undertale).", ["play_song"], ""),
            ("play sweden just once", "The normal version, no loop.", ["play_song"], ""),
            ("play how to cook rice", "Picks the best matching video (no Shorts, no live streams) and plays it.", ["play_youtube"], ""),
            ("google how to cook rice  /  search YouTube for undertale lore", "Opens the search results in Zen. Also Reddit, Wikipedia, GitHub, Amazon, Maps and Images.", ["browser_search"], ""),
            ("queue bad apple  /  play undertale next", "Plays it after the current song ends.", ["queue_song"], ""),
            ("skip  /  play something like this", "The next queued song, or a YouTube mix based on what's playing that keeps going.", ["music"], ""),
            ("pause the music  /  resume  /  stop the music  /  what's in the queue?", "NEXUS's own song first, otherwise whatever else is playing.", ["music"], ""),
            ("what song is this?  /  what's playing?", "Title, channel, position and what's queued next.", ["now_playing"], ""),
            ("previous track  /  pause Spotify", "Controls any media player (Spotify, YouTube, mpv…).", ["media_control"], ""),
            ("volume to 40  /  turn it up  /  mute", "System volume.", ["set_volume"], ""),
        ],
    },
    {
        "section": "Email (Gmail in Zen)",
        "icon": "\uf0e0",
        "items": [
            ("draft an email to sam@example.com saying I'll be late on Friday", "Writes the whole email and opens it as a Gmail draft for you to check.", ["draft_email"], ""),
            ("write a polite email to my landlord about the broken heater", "Drafts it; tell it the address or fill it in yourself.", ["draft_email"], ""),
            ("send it", "Sends the open Gmail draft.", ["send_email"], "Always asks, showing the real recipient and subject"),
            ("draft an email to … then open YouTube", "Multi-step: does each part in order.", ["draft_email", "open_url"], ""),
        ],
    },
    {
        "section": "Apps, windows & workspaces",
        "icon": "\uf2d0",
        "items": [
            ("open the file manager  /  open a terminal  /  open Zen", "Launches an installed app.", ["open_application"], ""),
            ("what apps do I have for video editing?", "Searches installed apps.", ["list_applications"], ""),
            ("what windows are open?  /  what am I focused on?", "Lists windows.", ["list_windows", "get_active_window"], ""),
            ("focus the terminal", "Brings a window to the front.", ["focus_window"], ""),
            ("close the Discord window", "Closes a window.", ["close_window"], "Asks first (unsaved work)"),
            ("make this window float  /  fullscreen  /  pin it", "Window layout.", ["arrange_window"], ""),
            ("go to workspace 3  /  move Spotify to workspace 5", "Workspaces.", ["switch_workspace", "move_window_to_workspace"], ""),
            ("list my workspaces", "Workspace overview.", ["list_workspaces"], ""),
        ],
    },
    {
        "section": "Keyboard & mouse (any app)",
        "icon": "\uf11c",
        "items": [
            ("type 'see you at 6' in the chat window", "Types into the focused window.", ["type_text"], "Asks before pressing Enter"),
            ("press Ctrl+S  /  press Escape", "Sends a shortcut.", ["send_shortcut"], "Asks for Super-key shortcuts"),
            ("click the Save button", "Finds the text on screen (OCR) and clicks it.", ["click_on_screen"], "Asks first"),
            ("where is the Settings button on screen?", "Locates text on screen.", ["find_on_screen"], ""),
        ],
    },
    {
        "section": "Screen & images",
        "icon": "\uf108",
        "items": [
            ("what's on my screen?  /  explain this error", "Looks at the screen with the vision model.", ["analyse_screen"], ""),
            ("where do I click to export?  /  which button is Settings?", "Finds the control by its text and rings it on screen for a few seconds (on KDE it moves the pointer there). Never clicks.", ["point_at"], ""),
            ("tell me when the export finishes  /  watch my screen for an error", "Looks at the screen every 30 s (OCR, screenshots deleted at once) for up to 2 hours and says when it sees it. Asks first; shows 👁 in the panel.", ["watch_screen"], "asks"),
            ("what's this bit?  /  look at this part of my screen", "Drag a box around the part to look at (slurp on Hyprland, Spectacle on KDE); only that area is captured.", ["analyse_screen"], ""),
            ("read the text on my screen", "Fast OCR of the screen or focused window.", ["read_screen_text"], ""),
            ("take a screenshot", "Saves to ~/Pictures/Screenshots.", ["save_screenshot"], ""),
            ("describe ~/Pictures/photo.jpg  /  read the text in this image", "Analyses an image file.", ["analyse_image"], ""),
            ("compare these two screenshots", "Pixel difference between images.", ["compare_images"], ""),
        ],
    },
    {
        "section": "Files & folders",
        "icon": "\uf07b",
        "items": [
            ("what's in my Downloads?", "Lists a folder, newest first.", ["list_directory"], ""),
            ("find my CV  /  find all PDFs in Documents", "Finds files by name.", ["search_files"], ""),
            ("which files mention 'invoice'?", "Searches inside text files.", ["search_text"], ""),
            ("read ~/notes/todo.md", "Reads a text file.", ["read_file"], ""),
            ("create notes.txt on the Desktop with …", "Creates a new file.", ["create_file"], ""),
            ("in todo.md change 'buy milk' to 'buy oat milk'", "Edits a file (backup kept).", ["edit_file"], "Asks first"),
            ("make a folder called Projects/site", "Creates folders.", ["make_directory"], ""),
            ("rename a.txt to b.txt  /  move it to Documents", "Moves or renames (never overwrites).", ["move_path"], "Asks first"),
            ("delete old.log", "Moves it to the trash (recoverable).", ["delete_path"], "Always asks"),
            ("open the Downloads folder  /  open report.pdf", "Opens with the default app.", ["open_path"], ""),
        ],
    },
    {
        "section": "System",
        "icon": "\uf2db",
        "items": [
            ("how's my system?  /  what GPU do I have?  /  battery?", "OS, CPU, memory, GPU, battery, uptime.", ["get_system_information"], ""),
            ("how much disk space do I have left?", "Disk usage per drive or folder.", ["inspect_disk_usage"], ""),
            ("what's using my CPU / RAM?", "Top processes.", ["inspect_processes"], ""),
            ("am I connected to Wi-Fi?  /  what's my IP?", "Local network status.", ["inspect_network_status"], ""),
            ("run git status in ~/NEXUS", "Runs one program (no shell tricks).", ["run_command"], "Asks unless it's read-only"),
            ("what's the date?", "Date and time.", ["get_datetime"], ""),
            ("how's my laptop doing?  /  is it overheating?  /  why is it slow?", "CPU and GPU temperature, GPU memory, RAM, battery, disk and the busiest app right now.", ["laptop_health"], ""),
        ],
    },
    {
        "section": "Coding",
        "icon": "\uf121",
        "items": [
            ("write a Python script that renames my screenshots by date", "Writes one file offline with the local coding model (qwen2.5-coder:3b) and checks Python syntax.", ["write_code"], "Asks before rewriting an existing file"),
            ("make that script also skip hidden files", "Rewrites the file it just wrote; a backup is kept.", ["write_code"], "Asks before changing an existing file"),
            ("build me a weather app in ~/Projects/weather  /  fix the failing tests in ~/NEXUS, use Claude", "Opens Claude Code in a kitty window in that folder with your request. You follow and approve its edits there.", ["code_with_claude"], "Always asks (your request goes to Anthropic)"),
            ("(highlight text anywhere, press SUPER+X)", "Explains the highlighted error, code or text in the panel: what went wrong and how to fix it, what code does, or a plain summary.", [], ""),
            ("find my projects", "Finds git repos and code folders.", ["find_projects"], ""),
            ("what changed in ~/NEXUS?", "Git branch, changes, recent commits.", ["inspect_git_status"], ""),
            ("run the tests in ~/NEXUS", "Detects and runs the test suite.", ["run_tests"], "Asks first"),
            ("are all dependencies installed for this project?", "Checks manifests vs. installed packages.", ["check_project_dependencies"], ""),
        ],
    },
    {
        "section": "Devices",
        "icon": "\uf1e6",
        "items": [
            ("brighter  /  set the screen to 40%  /  keyboard light off", "Screen and keyboard backlight.", ["set_brightness"], ""),
            ("night light on", "Warm screen tint (hyprsunset).", ["night_light"], ""),
            ("connect my Airdopes  /  disconnect the headphones", "Paired Bluetooth devices by name.", ["bluetooth_connect"], ""),
            ("what's connected over Bluetooth?  /  turn Bluetooth off", "Lists devices or switches the radio.", ["bluetooth_devices", "bluetooth_power"], ""),
            ("what Wi-Fi networks are around?  /  switch to 2ND FLOOR _5G", "Lists networks; joins saved ones.", ["wifi_networks", "wifi_connect"], "Asks before switching networks"),
            ("lock the screen", "Needs hyprlock, swaylock or gtklock.", ["lock_screen"], ""),
            ("I'm heading out  /  go into away mode  /  I'm back  /  how's the battery?", "Away mode: minimum power (power-saver, screen dimmed and locked, mic off, kept awake) while NEXUS and agents keep running for the phone app. Unlock to come back.", ["away_mode"], ""),
            ("call yourself Friday  /  also answer to Jay  /  stop answering to Jay  /  what's your name?",
             "A new name: it introduces itself by it and wakes to it (plus common mishearings). From a terminal: nexus --rename Friday --also Fri,Jay", ["assistant_name"], ""),
            ("how's the homelab?  /  homelab addresses  /  Jellyfin logs  /  restart Pi-hole  /  update Immich",
             "Your homelab's Docker apps: status, where to open each one and logs run freely; restarting or updating always asks first.", ["homelab"], ""),
            ("sync my login screen  /  match the boot menu to my wallpaper", "Re-colours GRUB and SDDM (Nimbus) to the current wallpaper.", ["sync_boot_theme"], "You type your password in the terminal it opens"),
            ("suspend  /  restart  /  shut down", "Power actions.", ["power_action"], "Always asks"),
            ("ring my phone  /  send this to my phone  /  text Mum I'm late", "Your phone over KDE Connect (pair it in the KDE Connect app first). “This” = your clipboard.", ["phone"], "Asks for sharing and texts"),
            ("read my last text  /  is my phone charging?", "Messages your phone mirrors to the laptop, and its battery.", ["phone_messages", "phone_status"], ""),
            ("turn off the bedroom lamp", "Home Assistant, if you set it up.", ["smart_home"], ""),
        ],
    },
    {
        "section": "Web research",
        "icon": "\uf002",
        "items": [
            ("look up the latest Hyprland release", "Searches the web (DuckDuckGo) and answers.", ["search_web"], "Asks first (your query goes to the internet)"),
            ("summarise https://example.com/article", "Downloads and reads a page.", ["retrieve_webpage"], "Asks first (contacts that site)"),
        ],
    },
    {
        "section": "Timers, focus, to-dos & maths",
        "icon": "\uf2f2",
        "items": [
            ("set a tea timer for 3 minutes  /  90 second timer", "Rings to the second: says it and notifies. The last minute counts down on the island.", ["set_timer"], ""),
            ("how long is left on my timer?  /  cancel the pasta timer", "Lists or stops timers.", ["list_timers", "cancel_timer"], ""),
            ("pause the timer  /  resume my timer  /  snooze  /  ten more minutes", "Pauses or resumes timers; snooze rings the one that just went off again later.", ["timer_control"], ""),
            ("start a stopwatch  /  how long on the stopwatch?  /  stop the stopwatch", "A stopwatch that counts up (pause it like a timer).", ["stopwatch"], ""),
            ("focus mode for 45 minutes  /  stop focus mode", "Silences small talk, NEXUS notifications and Do Not Disturb, then tells you when it's over.", ["focus_mode"], ""),
            ("start a pomodoro  /  pomodoro 50/10, 3 rounds  /  skip the break  /  how's my pomodoro  /  stop the pomodoro",
             "Rounds of focus (Do Not Disturb on) with 5-minute breaks and a 15-minute break every 4th round; NEXUS announces each change.", ["pomodoro"], ""),
            ("add buy milk and email Sam to my to-do list", "A simple to-do list; open items come up in the morning briefing.", ["add_todo"], ""),
            ("what's on my to-do list?  /  tick off buy milk", "Read, tick off or remove to-dos.", ["list_todos", "complete_todo"], ""),
            ("what's 17.5% of 2340?  /  sqrt(2) times 40", "Exact maths, never guessed.", ["calculate"], ""),
            ("convert 5 miles to km  /  72 fahrenheit in celsius", "Length, weight, volume, temperature, data sizes, speed, time, area, energy.", ["convert_units"], ""),
            ("do not disturb on  /  turn off DND", "Silences notification pop-ups and NEXUS's own chatter; urgent reminders still come through.", ["do_not_disturb"], ""),
            ("is my mic muted?  /  unmute my microphone  /  set the mic to 60%", "The system microphone; NEXUS also warns you when it gets muted.", ["microphone"], ""),
            ("how many voice credits do I have left?", "ElevenLabs characters left this month; it switches to the local voice before they run out.", ["voice_credits"], ""),
            ("turn on the WhatsApp bot  /  is the WhatsApp bot on?", "Chat with NEXUS from your phone over WhatsApp (setup in docs/WHATSAPP.md). Only your number is answered; risky actions still need your OK on the PC.", ["whatsapp_bot"], "asks"),
            ("speak in my discord call  /  stop talking in the call", "Adds a temporary microphone, 'NEXUS Mic (you + NEXUS)', carrying your voice and NEXUS's; pick it in your call app. Asks first.", ["call_microphone"], "asks"),
            ("give your voice a radio effect  /  use the jarvis effect  /  no voice effect", "An effect on NEXUS's voice for the current mode: radio, reverb, jarvis or helmet.", ["voice_effect"], ""),
            ("what does my lease say about notice periods?  /  add ~/Downloads/manual.pdf to memory  /  save a note: the wifi router is in the hall cupboard", "The Memory library: answers from files and notes you added (Memory page: drop files, pick them or type a note), and says which items it used.", ["memory_library"], ""),
            ("work on this in the background: research budget mechanical keyboards and save a comparison to my notes", "Agent mode: plans the goal and works through it with tools while you carry on; plan, live steps and the action log are on the Agent page.", ["agent_task"], ""),
            ("every weekday at 9, have the agent check the news and save a summary to my notes", "Scheduled agent goals (once, daily, weekdays, weekly, hourly). Always asks first; listed on the Agent page with a remove button.", ["schedule_agent"], "asks"),
            ("save that as a skill called invoice check  /  run the invoice check skill  /  import the skill in ~/skills/pdf", "Reusable agent skills (SKILL.md): save a successful run, run one, or import one (you see it first; only its text is used).", ["skills"], ""),
            ("how is the agent doing?  /  pause the agent  /  stop that task", "Checks, pauses, resumes or stops agent runs.", ["agent_control"], ""),
            ("compare these three laptops in a table  /  chart my week  /  quiz me on capitals", "Shows a table, a bar or line chart, or a quiz you can retry, in the panel's chat.", ["show_card"], ""),
            ("work out the compound interest on 5000 at 4% for 10 years with python", "Runs a Python script in a sandbox with no internet and no access to your files; files it makes go to ~/Documents/NEXUS/python.", ["run_python"], ""),
            ("how much have I spent on cloud models?", "This month's spending on the optional cloud AI models and the monthly limit.", ["cloud_usage"], ""),
            ("think hard about how to structure my thesis", "Starting a request with \"think hard\" turns on reasoning (and the heavy model, if set) for that one request.", [], ""),
        ],
    },
    {
        "section": "Reminders & routines",
        "icon": "\uf017",
        "items": [
            ("remind me in 20 minutes to take the pizza out", "Desktop notification later.", ["set_reminder"], ""),
            ("remind me at 18:30 to call mum", "At a time today/tomorrow.", ["set_reminder"], ""),
            ("every weekday at 9 open my email and the calendar", "Creates a routine.", ["create_routine"], "Asks first"),
            ("when I say goodnight, lock the screen, pause the music and mute notifications", "Makes a spoken routine: it works out each step, shows you the exact actions to approve, then “Nexus, goodnight” runs them.", ["create_voice_routine"], ""),
            ("when I say study mode, start a 50 minute focus session and play lofi hip hop", "One phrase, several steps: approve once, then “Nexus, study mode” does it all.", ["create_voice_routine"], ""),
            ("what routines do I have?  /  run the morning routine", "Lists or runs routines.", ["list_routines", "run_routine"], ""),
            ("pause the morning routine  /  delete it", "Enable, disable, delete.", ["set_routine_enabled", "delete_routine"], "Delete asks"),
            ("notify me when … / mute notifications", "Notifications and focus mode.", ["send_notification", "set_notifications_muted"], ""),
        ],
    },
    {
        "section": "Memory",
        "icon": "\uf5dc",
        "items": [
            ("remember that my sister's name is Aisha", "Saves a fact for future sessions.", ["remember"], ""),
            ("what do you know about my projects?", "Searches what it remembers.", ["search_memory"], ""),
            ("forget that", "Deletes a memory.", ["forget_memory"], "Asks first"),
            ("no, I meant …", "When you correct it, it saves a short lesson (e.g. “ten” in a timer means minutes) and follows it next time.", [], ""),
        ],
    },
    {
        "section": "Audio files",
        "icon": "\uf1c7",
        "items": [
            ("transcribe ~/Music/voice-note.ogg", "Speech to text with whisper.cpp.", ["transcribe_audio"], ""),
        ],
    },
]

SHORTCUTS: list[tuple[str, str]] = [
    ("Click the capsule", "Open / close the sidebar"),
    ("Right-click the capsule", "Talk now (no wake word)"),
    ("Middle-click the capsule", "Show / hide the last reply"),
    ("■ in the capsule", "Stop what NEXUS is doing"),
    ("Esc in the sidebar", "Close it"),
    ("nexus --toggle / --activate / --cancel", "The same from a terminal or keybind"),
]


def as_json() -> list[dict]:
    return [
        {"section": g["section"], "icon": g["icon"],
         "items": [{"say": say, "does": does, "tools": tools, "asks": asks} for say, does, tools, asks in g["items"]]}
        for g in CATALOG
    ]


def as_markdown() -> str:
    out = [
        "# What you can say to NEXUS",
        "",
        "Say **“Nexus”**, wait for the capsule to say *Listening*, then talk — or say it in one breath",
        "(“Nexus, open YouTube”). You can also type any of these in the sidebar.",
        "These are examples, not fixed phrases: any wording with the same meaning works, and you can",
        "chain steps (“draft an email to … then open YouTube”).",
        "",
        "Anything marked *asks* pops up an **Allow this?** card (and asks out loud); NEXUS never",
        "does those on its own. See [SECURITY.md](SECURITY.md).",
        "",
        "<!-- generated by `python -m nexus.ui.commands_catalog`; edit nexus/ui/commands_catalog.py -->",
        "",
    ]
    for g in CATALOG:
        out += [f"## {g['section']}", "", "| Say | What happens |", "|---|---|"]
        for say, does, _tools, asks in g["items"]:
            note = f" *Asks: {asks}.*" if asks.startswith(("Asks", "Always")) else (f" *{asks}.*" if asks else "")
            out.append(f"| {say.replace('|', '/')} | {does}{note} |")
        out.append("")
    out += ["## Capsule & keyboard", "", "| Do | What happens |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in SHORTCUTS]
    return "\n".join(out) + "\n"


def write(root: Path | None = None) -> None:
    root = root or Path(__file__).resolve().parents[2]
    shell = Path(__file__).parent / "shell" / "commands.json"
    shell.write_text(json.dumps({"groups": as_json(), "shortcuts": [{"key": k, "does": v} for k, v in SHORTCUTS]},
                                ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (root / "docs" / "COMMANDS.md").write_text(as_markdown(), encoding="utf-8")


if __name__ == "__main__":
    write()
    print("wrote nexus/ui/shell/commands.json and docs/COMMANDS.md")
