from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from veruska_bot.db import Database
from veruska_bot.models import CalendarEventData


class CalendarSync:
    """Creates deduplicated Google Calendar events for detected appointments."""

    def __init__(
        self,
        calendar_client: Any,
        db: Database,
        timezone: str = "Europe/Madrid",
    ) -> None:
        self._client = calendar_client
        self._db = db
        self.timezone = timezone
        self._io_lock = asyncio.Lock()

    def _normalize_times(self, event: CalendarEventData) -> tuple[dict[str, str], dict[str, str]]:
        tz = ZoneInfo(self.timezone)
        start_raw = event.start_iso.strip()
        if len(start_raw) == 10:
            # All-day date YYYY-MM-DD: Google Calendar end.date is exclusive
            start_d = date.fromisoformat(start_raw)
            if event.end_iso and len(event.end_iso.strip()) >= 10:
                end_d = date.fromisoformat(event.end_iso.strip()[:10])
                if end_d <= start_d:
                    end_d = start_d + timedelta(days=1)
            else:
                end_d = start_d + timedelta(days=1)
            return ({"date": start_d.isoformat()}, {"date": end_d.isoformat()})

        start_dt = datetime.fromisoformat(start_raw)
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=tz)

        if event.end_iso:
            end_dt = datetime.fromisoformat(event.end_iso.strip())
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=tz)
        else:
            end_dt = start_dt + timedelta(hours=1)

        return (
            {"dateTime": start_dt.isoformat(), "timeZone": self.timezone},
            {"dateTime": end_dt.isoformat(), "timeZone": self.timezone},
        )

    async def create_event_if_new(
        self, source_key: str, event: CalendarEventData
    ) -> str | None:
        if await self._db.has_calendar_event_for_source(source_key):
            return None

        start_spec, end_spec = self._normalize_times(event)
        body: dict[str, Any] = {
            "summary": event.title,
            "start": start_spec,
            "end": end_spec,
            "reminders": {
                "useDefault": False,
                "overrides": [
                    {"method": "popup", "minutes": 1440},
                    {"method": "popup", "minutes": 120},
                ],
            },
        }
        if event.location:
            body["location"] = event.location

        async with self._io_lock:
            created = await asyncio.to_thread(
                lambda: self._client.events().insert(calendarId="primary", body=body).execute()
            )
        event_id = str(created["id"])
        await self._db.record_calendar_event(source_key, event_id)
        return event_id
