from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from veruska_bot.calendar_sync import CalendarSync
from veruska_bot.db import Database
from veruska_bot.models import CalendarEventData, SchoolEventEntry, SchoolEventType

logger = logging.getLogger(__name__)

MAX_ICAL_BYTES = 2 * 1024 * 1024  # 2 MB safety cap

_BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "supervisor",
        "homeassistant",
        "hassio",
        "metadata.google.internal",
        "metadata",
    }
)
_ICAL_UNESCAPE_RE = re.compile(r"\\([nN,;\\])")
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


def _is_public_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return bool(ip.is_global) and not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _is_safe_ical_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in _BLOCKED_HOSTS or host.endswith((".local", ".internal")):
        return False
    try:
        ipaddress.ip_address(host)
        return _is_public_ip(host)
    except ValueError:
        return True


async def _dns_resolves_only_public(url: str) -> bool:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return _is_public_ip(host)
    except ValueError:
        pass
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    return all(_is_public_ip(str(info[4][0])) for info in infos)


def _unescape_ical_text(val: str) -> str:
    return _ICAL_UNESCAPE_RE.sub(
        lambda m: "\n" if m.group(1) in ("n", "N") else m.group(1),
        val,
    ).strip()


def _parse_ical_dt(raw: str, timezone: str, tzid: str | None = None) -> tuple[str, str] | None:
    """Return (YYYY-MM-DD, ISO start_iso in target timezone) or None if malformed."""
    val = raw.strip()
    target_tz = ZoneInfo(timezone)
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
            dt = dt.replace(tzinfo=UTC).astimezone(target_tz)
        elif tzid:
            try:
                src_tz = ZoneInfo(tzid.strip().strip('"'))
            except ZoneInfoNotFoundError:
                src_tz = target_tz
            dt = dt.replace(tzinfo=src_tz).astimezone(target_tz)
        else:
            dt = dt.replace(tzinfo=target_tz)
        return dt.date().isoformat(), dt.isoformat()
    except ValueError:
        return None


def _extract_tzid(key_part: str) -> str | None:
    for param in key_part.split(";")[1:]:
        if "=" in param:
            pk, pv = param.split("=", 1)
            if pk.strip().upper() == "TZID":
                return pv.strip().strip('"')
    return None


def _classify_ical_event(title: str, description: str) -> SchoolEventType:
    combined = f"{title} {description}"
    if _EXAM_RE.search(combined):
        return "exam"
    if _TRIP_RE.search(title):
        return "trip"
    if _HOMEWORK_RE.search(combined):
        return "homework"
    if _TRIP_RE.search(combined):
        return "trip"
    return "meeting"


def parse_ical_events(ics_text: str, timezone: str = "Europe/Madrid") -> list[ParsedIcalEvent]:
    """Parse VEVENT blocks from an RFC 5545 .ics string with line unfolding & VALARM isolation."""
    if not ics_text:
        return []
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text)
    lines = re.split(r"\r?\n", unfolded)

    events: list[ParsedIcalEvent] = []
    in_event = False
    subcomponent_depth = 0
    props: dict[str, tuple[str, str | None]] = {}

    for line in lines:
        upper_stripped = line.strip().upper()
        if upper_stripped == "BEGIN:VEVENT":
            in_event = True
            subcomponent_depth = 0
            props = {}
            continue
        if upper_stripped == "END:VEVENT" and in_event:
            in_event = False
            subcomponent_depth = 0
            start_raw, start_tzid = props.get("DTSTART", ("", None))
            start_parsed = _parse_ical_dt(start_raw, timezone, tzid=start_tzid)
            summary = _unescape_ical_text(props.get("SUMMARY", ("", None))[0])
            if not start_parsed or not summary:
                continue
            event_date, start_iso = start_parsed
            end_iso: str | None = None
            if "DTEND" in props:
                end_raw, end_tzid = props["DTEND"]
                end_parsed = _parse_ical_dt(end_raw, timezone, tzid=end_tzid)
                end_iso = end_parsed[1] if end_parsed else None
            desc = _unescape_ical_text(props.get("DESCRIPTION", ("", None))[0])
            loc = _unescape_ical_text(props.get("LOCATION", ("", None))[0]) or None
            uid = props.get("UID", ("", None))[0].strip() or f"{event_date}:{summary[:60]}"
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
        if not in_event:
            continue
        if upper_stripped.startswith("BEGIN:"):
            subcomponent_depth += 1
            continue
        if upper_stripped.startswith("END:"):
            subcomponent_depth = max(0, subcomponent_depth - 1)
            continue
        if subcomponent_depth > 0 or ":" not in line:
            continue
        key_part, val_part = line.split(":", 1)
        base_key = key_part.split(";", 1)[0].strip().upper()
        if base_key in ("UID", "DTSTART", "DTEND", "SUMMARY", "DESCRIPTION", "LOCATION"):
            props[base_key] = (val_part, _extract_tzid(key_part))

    return events


async def sync_esemtia_ical_feed(
    url: str,
    db: Database,
    calendar: CalendarSync | None,
    now: datetime,
    *,
    timezone: str = "Europe/Madrid",
    http_client: httpx.AsyncClient | None = None,
    verify_dns: bool | None = None,
) -> int | None:
    """Fetch an optional Esemtia iCal URL, store upcoming events in SQLite and Google Calendar.

    Returns synced event count on success, or None if validation/network/size check failed.
    """
    if not _is_safe_ical_url(url):
        logger.warning("Skipping unsafe or empty Esemtia iCal URL.")
        return None

    do_dns = (http_client is None) if verify_dns is None else verify_dns
    if do_dns and not await _dns_resolves_only_public(url):
        logger.warning("Blocked Esemtia iCal URL resolving to non-public IP.")
        return None

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=15.0, follow_redirects=False)
    try:
        if hasattr(client, "stream") and callable(client.stream):
            async with client.stream("GET", url.strip()) as resp:
                resp.raise_for_status()
                cl_hdr = resp.headers.get("content-length") if getattr(resp, "headers", None) else None
                if cl_hdr and cl_hdr.isdigit() and int(cl_hdr) > MAX_ICAL_BYTES:
                    logger.warning("Esemtia iCal Content-Length exceeded 2 MB cap (%s).", cl_hdr)
                    return None
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_ICAL_BYTES:
                        logger.warning("Esemtia iCal stream exceeded 2 MB safety cap.")
                        return None
                    chunks.append(chunk)
                ics_text = b"".join(chunks).decode("utf-8", errors="replace")
        else:
            resp = await client.get(url.strip())
            resp.raise_for_status()
            raw_bytes = resp.content
            if len(raw_bytes) > MAX_ICAL_BYTES:
                logger.warning("Esemtia iCal feed exceeded 2 MB safety cap (%s bytes).", len(raw_bytes))
                return None
            ics_text = resp.text or raw_bytes.decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed fetching Esemtia iCal feed: %s", exc)
        return None
    finally:
        if owns_client:
            await client.aclose()

    try:
        parsed = parse_ical_events(ics_text, timezone=timezone)
        tz = ZoneInfo(timezone)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed parsing Esemtia iCal feed: %s", exc)
        return None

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
