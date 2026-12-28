from __future__ import annotations

import ipaddress
import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

from veruska_bot.calendar_sync import CalendarSync
from veruska_bot.db import Database
from veruska_bot.models import CalendarEventData, SchoolEventEntry, SchoolEventType

logger = logging.getLogger(__name__)

MAX_ICAL_BYTES = 2 * 1024 * 1024  # 2 MB safety cap

_EXAM_RE = re.compile(r"(?<!\w)(?:ex[aà]men(?:es|s)?|prova|control|avaluaci[oó]|evaluaci[oó]n)(?!\w)", re.IGNORECASE)
_HOMEWORK_RE = re.compile(r"(?<!\w)(?:deures|deberes|tasca|tarea|entrega|treball|trabajo)(?!\w)", re.IGNORECASE)
_TRIP_RE = re.compile(r"(?<!\w)(?:excursi[oó]n?|sortida|salida|col[oò]nies|visita|teatre|museu)(?!\w)", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedIcalEvent:
    uid: str
    event_type: SchoolEventType
    title: str
    description: str
    event_date: str
    start_iso: str
    end_iso: str | None = None
    location: str | None = None


def _is_safe_ical_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "supervisor", "homeassistant"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    except ValueError:
        pass
    return True


def _unescape_ical_text(val: str) -> str:
    # Unescape RFC 5545 text escapes carefully
    out = val.replace("\\n", "\n").replace("\\N", "\n")
    out = out.replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")
    return out.strip()


def _parse_ical_dt(raw: str, timezone: str) -> tuple[str, str] | None:
    """Return (YYYY-MM-DD, ISO start_iso) or None if malformed."""
    val = raw.strip()
    tz = ZoneInfo(timezone)
    if re.fullmatch(r"\d{8}", val):
        try:
            d = date(int(val[0:4]), int(val[4:6]), int(val[6:8]))
            return d.isoformat(), d.isoformat()
        except ValueError:
            return None
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z?)", val)
    if not m:
        return None
    try:
        y, mo, da, hh, mm, ss, zulu = m.groups()
        dt = datetime(int(y), int(mo), int(da), int(hh), int(mm), int(ss))
        if zulu == "Z":
            dt = dt.replace(tzinfo=UTC).astimezone(tz)
        else:
            dt = dt.replace(tzinfo=tz)
        return dt.date().isoformat(), dt.isoformat()
    except ValueError:
        return None


def _classify_ical_event(title: str, description: str) -> SchoolEventType:
    combined = f"{title} {description}"
    if _EXAM_RE.search(combined):
        return "exam"
    if _HOMEWORK_RE.search(combined):
        return "homework"
    if _TRIP_RE.search(combined):
        return "trip"
    return "meeting"


def parse_ical_events(ics_text: str, timezone: str = "Europe/Madrid") -> list[ParsedIcalEvent]:
    """Parse VEVENT blocks from an RFC 5545 .ics string with line unfolding."""
    if not ics_text:
        return []
    # RFC 5545 line unfolding: CRLF or LF followed by single space/tab
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text)
    lines = re.split(r"\r?\n", unfolded)

    events: list[ParsedIcalEvent] = []
    in_event = False
    props: dict[str, str] = {}

    for line in lines:
        stripped = line.strip()
        if stripped == "BEGIN:VEVENT":
            in_event = True
            props = {}
            continue
        if stripped == "END:VEVENT" and in_event:
            in_event = False
            start_parsed = _parse_ical_dt(props.get("DTSTART", ""), timezone)
            summary = _unescape_ical_text(props.get("SUMMARY", ""))
            if not start_parsed or not summary:
                continue
            event_date, start_iso = start_parsed
            end_parsed = _parse_ical_dt(props.get("DTEND", ""), timezone) if props.get("DTEND") else None
            end_iso = end_parsed[1] if end_parsed else None
            desc = _unescape_ical_text(props.get("DESCRIPTION", ""))
            loc = _unescape_ical_text(props.get("LOCATION", "")) or None
            uid = props.get("UID", "").strip() or f"{event_date}:{summary[:60]}"
            events.append(
                ParsedIcalEvent(
                    uid=uid,
                    event_type=_classify_ical_event(summary, desc),
                    title=summary,
                    description=desc,
                    event_date=event_date,
                    start_iso=start_iso,
                    end_iso=end_iso,
                    location=loc,
                )
            )
            continue
        if not in_event or ":" not in line:
            continue
        key_part, val_part = line.split(":", 1)
        base_key = key_part.split(";", 1)[0].strip().upper()
        if base_key in ("UID", "DTSTART", "DTEND", "SUMMARY", "DESCRIPTION", "LOCATION"):
            props[base_key] = val_part

    return events


async def sync_esemtia_ical_feed(
    url: str,
    db: Database,
    calendar: CalendarSync | None,
    now: datetime,
    *,
    timezone: str = "Europe/Madrid",
    http_client: httpx.AsyncClient | None = None,
) -> int:
    """Fetch an optional Esemtia iCal URL, store upcoming events in SQLite and Google Calendar."""
    if not _is_safe_ical_url(url):
        logger.warning("Skipping unsafe or empty Esemtia iCal URL.")
        return 0

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=15.0, follow_redirects=False)
    try:
        resp = await client.get(url.strip())
        resp.raise_for_status()
        raw_bytes = resp.content
        if len(raw_bytes) > MAX_ICAL_BYTES:
            logger.warning("Esemtia iCal feed exceeded 2 MB safety cap (%s bytes).", len(raw_bytes))
            return 0
        ics_text = resp.text or raw_bytes.decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed fetching Esemtia iCal feed: %s", exc)
        return 0
    finally:
        if owns_client:
            await client.aclose()

    parsed = parse_ical_events(ics_text, timezone=timezone)
    tz = ZoneInfo(timezone)
    today = now.astimezone(tz).date()
    min_d = (today - timedelta(days=1)).isoformat()
    max_d = (today + timedelta(days=180)).isoformat()

    synced = 0
    for ev in parsed:
        if not (min_d <= ev.event_date <= max_d):
            continue
        source_uid = f"esemtia_ical:{ev.uid}"
        await db.record_school_event(
            None,
            SchoolEventEntry(
                event_type=ev.event_type,
                title_es=ev.title,
                event_date=ev.event_date,
                summary_es=ev.description[:400],
            ),
            source_uid=source_uid,
        )
        if calendar is not None:
            try:
                await calendar.create_event_if_new(
                    source_uid,
                    CalendarEventData(
                        title=f"🎒 {ev.title}",
                        start_iso=ev.start_iso,
                        end_iso=ev.end_iso,
                        location=ev.location,
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed syncing iCal event %s to Calendar: %s", ev.uid, exc)
        synced += 1
    return synced
