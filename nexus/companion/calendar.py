"""Calendar from iCalendar sources: local .ics files and/or a private iCal URL
(e.g. Google Calendar → Settings → "Secret address in iCal format").

The URL is a credential, so it lives in its own 0600 file, never in config or logs.
"""

from __future__ import annotations

import logging
import os
import stat
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

log = logging.getLogger("nexus.companion")
_cache: dict[str, tuple[float, bytes]] = {}


class CalendarError(RuntimeError):
    pass


def _url(config) -> str | None:
    env = os.environ.get("NEXUS_CALENDAR_URL")
    if env:
        return env.strip()
    path = Path(config.calendar_url_file).expanduser()
    if not path.is_file():
        return None
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        path.chmod(0o600)  # it's a credential
    text = path.read_text(encoding="utf-8").strip()
    return text or None


def configured(config) -> bool:
    return bool(_url(config) or any(Path(f).expanduser().is_file() for f in config.calendar_files))


async def _sources(config) -> list[bytes]:
    out = [Path(f).expanduser().read_bytes() for f in config.calendar_files if Path(f).expanduser().is_file()]
    url = _url(config)
    if url:
        url = url.replace("webcal://", "https://", 1)
        hit = _cache.get(url)
        if hit and time.time() - hit[0] < 600:
            out.append(hit[1])
        else:
            try:
                async with httpx.AsyncClient(timeout=15, follow_redirects=True) as c:
                    r = await c.get(url)
                    r.raise_for_status()
            except httpx.HTTPError as exc:
                # never log the URL itself
                raise CalendarError(f"couldn't fetch the calendar ({exc.__class__.__name__})") from None
            _cache[url] = (time.time(), r.content)
            out.append(r.content)
    return out


def _aware(dt) -> datetime:
    if isinstance(dt, datetime):
        return dt.astimezone() if dt.tzinfo else dt.astimezone()
    return datetime.combine(dt, datetime.min.time()).astimezone()


async def events(config, start: datetime, end: datetime) -> list[dict]:
    import icalendar
    import recurring_ical_events

    found = []
    for raw in await _sources(config):
        try:
            cal = icalendar.Calendar.from_ical(raw)
            for ev in recurring_ical_events.of(cal).between(start, end):
                s = ev.get("DTSTART").dt
                e = ev.get("DTEND").dt if ev.get("DTEND") else s
                all_day = isinstance(s, date) and not isinstance(s, datetime)
                found.append({
                    "title": str(ev.get("SUMMARY", "(no title)"))[:120],
                    "start": _aware(s), "end": _aware(e), "all_day": all_day,
                    "location": str(ev.get("LOCATION", ""))[:80],
                })
        except Exception as exc:
            log.warning("Calendar source unreadable: %s", exc.__class__.__name__)
    found.sort(key=lambda x: x["start"])
    return found


def describe(ev: dict) -> str:
    when = "all day" if ev["all_day"] else ev["start"].strftime("%H:%M") + "–" + ev["end"].strftime("%H:%M")
    return f"{when} {ev['title']}" + (f" ({ev['location']})" if ev["location"] else "")


async def day_agenda(config, which: str = "today") -> list[dict]:
    base = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    if which == "tomorrow":
        base += timedelta(days=1)
    return await events(config, base, base + timedelta(days=1))
