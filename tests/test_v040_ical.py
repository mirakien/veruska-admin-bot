from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.db import Database
from veruska_bot.esemtia_ical import parse_ical_events, sync_esemtia_ical_feed

MAD = ZoneInfo("Europe/Madrid")

SAMPLE_ICS = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:esemtia-exam-001@edu.esemtia.com\r\n"
    "DTSTART:20270115T090000Z\r\n"
    "DTEND:20270115T100000Z\r\n"
    "SUMMARY:Examen de Matemàtiques\\, Tema 4\r\n"
    "DESCRIPTION:Portar calculadora\\ni regle.\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:esemtia-trip-002@edu.esemtia.com\r\n"
    "DTSTART;VALUE=DATE:20270120\r\n"
    "SUMMARY:Excursió al CosmoCaixa\r\n"
    "END:VEVENT\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:esemtia-bad-date\r\n"
    "DTSTART:NOTADATE\r\n"
    "SUMMARY:Corrupt event\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


def test_parse_ical_events_handles_folding_utc_dates_and_bad_entries():
    events = parse_ical_events(SAMPLE_ICS, timezone="Europe/Madrid")
    assert len(events) == 2
    exam = events[0]
    assert exam.uid == "esemtia-exam-001@edu.esemtia.com"
    assert exam.event_type == "exam"
    assert exam.event_date == "2027-01-15"
    assert "Tema 4" in exam.title
    assert "\n" in exam.description

    trip = events[1]
    assert trip.event_type == "trip"
    assert trip.event_date == "2027-01-20"


async def test_sync_esemtia_ical_feed_validates_url_size_and_deduplicates(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        # Rejects non-http(s) URL
        bad = await sync_esemtia_ical_feed("file:///etc/passwd", db, None, datetime(2026, 12, 28, 12, 0, tzinfo=MAD))
        assert bad is None

        # Rejects oversized (>2 MB) feed
        big_resp = MagicMock(content=b"A" * (2 * 1024 * 1024 + 10), text="")
        big_resp.raise_for_status = MagicMock()
        big_client = MagicMock(spec=["get"], get=AsyncMock(return_value=big_resp))
        big_cnt = await sync_esemtia_ical_feed(
            "https://edu.esemtia.com/cal.ics", db, None, datetime(2026, 12, 28, 12, 0, tzinfo=MAD), http_client=big_client
        )
        assert big_cnt is None

        # Valid sync writes upcoming events & syncs Google Calendar without duplicates on second run
        ok_resp = MagicMock(content=SAMPLE_ICS.encode("utf-8"), text=SAMPLE_ICS)
        ok_resp.raise_for_status = MagicMock()
        ok_client = MagicMock(spec=["get"], get=AsyncMock(return_value=ok_resp))
        cal = MagicMock(create_event_if_new=AsyncMock(return_value="gcal-1"))

        cnt1 = await sync_esemtia_ical_feed(
            "https://edu.esemtia.com/cal.ics", db, cal, datetime(2026, 12, 28, 12, 0, tzinfo=MAD), http_client=ok_client
        )
        cnt2 = await sync_esemtia_ical_feed(
            "https://edu.esemtia.com/cal.ics", db, cal, datetime(2026, 12, 28, 12, 0, tzinfo=MAD), http_client=ok_client
        )
        assert cnt1 == 2 and cnt2 == 2
        assert len(await db.list_upcoming_school_events("2026-12-28")) == 2
    finally:
        await db.close()
