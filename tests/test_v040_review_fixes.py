from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.db import Database
from veruska_bot.esemtia_ical import (
    _is_safe_ical_url,
    _unescape_ical_text,
    parse_ical_events,
    sync_esemtia_ical_feed,
)
from veruska_bot.models import SchoolEventEntry, SchoolGradeEntry, TriageResult, is_failing_grade
from veruska_bot.orchestrator import AdminOrchestrator
from veruska_bot.telegram_bot import TelegramAssistant

MAD = ZoneInfo("Europe/Madrid")


def test_fix_1_3_4_5_ical_ssrf_tzid_valarm_and_unescape():
    # Fix #1: trailing dot, hassio, metadata, multicast blocked
    assert _is_safe_ical_url("http://localhost./a.ics") is False
    assert _is_safe_ical_url("http://hassio/a.ics") is False
    assert _is_safe_ical_url("http://metadata.google.internal/a.ics") is False
    assert _is_safe_ical_url("http://224.0.0.1/a.ics") is False

    # Fix #5: single-pass RFC 5545 unescape preserves escaped backslashes
    assert _unescape_ical_text(r"foo\\nbar") == r"foo\nbar"
    assert _unescape_ical_text(r"line1\nline2\, ok") == "line1\nline2, ok"

    # Fix #3 & #4: TZID=UTC converted to Europe/Madrid (+1h in Jan) AND VALARM does not overwrite DESCRIPTION
    ics = (
        "BEGIN:VCALENDAR\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:tz-valarm-1\r\n"
        "DTSTART;TZID=UTC:20270115T090000\r\n"
        "SUMMARY:Examen Mate\r\n"
        "DESCRIPTION:Real exam description\r\n"
        "BEGIN:VALARM\r\n"
        "ACTION:DISPLAY\r\n"
        "DESCRIPTION:Reminder alarm text\r\n"
        "END:VALARM\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    evs = parse_ical_events(ics, timezone="Europe/Madrid")
    assert len(evs) == 1
    assert evs[0].description == "Real exam description"
    assert "10:00:00+01:00" in evs[0].start_iso


async def test_fix_2_and_6_ical_streaming_size_cap_and_none_on_failure(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        # Streaming client yielding >2MB aborts and returns None (so main.py retries instead of 1h blackout!)
        @asynccontextmanager
        async def _big_stream(*args, **kwargs):
            resp = MagicMock()
            resp.headers = {"content-length": str(3 * 1024 * 1024)}
            resp.raise_for_status = MagicMock()

            async def _aiter():
                yield b"A" * (1024 * 1024)
                yield b"B" * (1024 * 1024 + 100)

            resp.aiter_bytes = _aiter
            yield resp

        client = MagicMock(stream=_big_stream)
        res = await sync_esemtia_ical_feed(
            "https://edu.esemtia.com/cal.ics",
            db,
            None,
            datetime(2026, 12, 28, 12, 0, tzinfo=MAD),
            http_client=client,
            verify_dns=False,
        )
        assert res is None
    finally:
        await db.close()


def test_fix_7_and_9_catalan_grades_contradictions_and_word_bounded_badges():
    # Fix #9: Catalan "No assoliment" & "NM" & contradictory "NA"+7.0 -> failing
    assert is_failing_grade("No assoliment", None) is True
    assert is_failing_grade("NM", None) is True
    assert is_failing_grade("NA", 7.0) is True
    assert is_failing_grade("Nota: 4,2", None) is True

    # Fix #9: Clear mistaken LLM is_below_average=True on unambiguous passing grade
    passing = SchoolGradeEntry(subject="Català", grade_text="AN", grade_numeric=7.5, is_below_average=True)
    assert passing.is_below_average is False

    # Fix #7: Word-bounded AE/AN in _grade_badge (never match SANCION / ANULADO / MAESTRO)
    assert TelegramAssistant._grade_badge({"grade_text": "ANULADO", "grade_numeric": None, "is_below_average": 0}) == "✅"
    assert TelegramAssistant._grade_badge({"grade_text": "SANCION", "grade_numeric": None, "is_below_average": 0}) == "✅"
    assert TelegramAssistant._grade_badge({"grade_text": "AE", "grade_numeric": None, "is_below_average": 0}) == "🌟"


async def test_fix_8_notas_chunks_messages_over_4096_chars(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        long_comment = "Observación muy detallada de la profesora sobre progreso en clase. " * 6
        grades = [
            SchoolGradeEntry(subject=f"Asignatura {i:02d}", grade_text="8.5", grade_numeric=8.5, term="1r Trimestre", comment_es=long_comment)
            for i in range(25)
        ]
        await db.upsert_school_grades(1, grades, recorded_date="2026-12-28")
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=False, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, MagicMock())
        u = MagicMock()
        u.effective_user.id = 111
        u.message.reply_text = AsyncMock()
        await assistant.cmd_notas(u, MagicMock())

        assert u.message.reply_text.await_count >= 2
        for call in u.message.reply_text.call_args_list:
            assert len(call.args[0]) <= 4096
    finally:
        await db.close()


async def test_fix_10_11_12_no_stale_grade_overwrite_and_no_duplicate_karim_re_alert(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        # Fix #10: Older grade (2026-11-10) MUST NOT overwrite newer grade (2026-12-20)
        await db.upsert_school_grades(
            1, [SchoolGradeEntry(subject="Matemàtiques", grade_text="7.0", grade_numeric=7.0, term="1r Trimestre")],
            recorded_date="2026-12-20",
        )
        await db.upsert_school_grades(
            2, [SchoolGradeEntry(subject="Matemàtiques", grade_text="4.0", grade_numeric=4.0, term="1r Trimestre")],
            recorded_date="2026-11-10",
        )
        rows = await db.list_school_grades()
        assert rows[0]["grade_numeric"] == 7.0

        # Fix #12: Re-uploading the exact same bulletin / absence screenshot does NOT duplicate event or re-alert Karim!
        ai = MagicMock(
            analyze_paper_document=AsyncMock(
                return_value=TriageResult(
                    classification="info_archive_only",
                    sender_org="Esemtia",
                    category="07_Escuela_Aythana",
                    urgency="low",
                    title_es="Boletín",
                    summary_es="Boletín",
                    school_grades=[SchoolGradeEntry(subject="Anglès", grade_text="NA", term="1r Trimestre")],
                    school_events=[SchoolEventEntry(event_type="absence", title_es="Falta hoy", event_date="2026-12-28", summary_es="Mañana")],
                )
            )
        )
        drive = MagicMock(upload_bytes=AsyncMock(return_value=("d1", "https://d")))
        notify_karim = AsyncMock()
        orch = AdminOrchestrator(
            db=db, gmail=MagicMock(), drive=drive, ai=ai, calendar=None, ha=None,
            notify_veruska=AsyncMock(), notify_karim_school=notify_karim,
        )
        now = datetime(2026, 12, 28, 12, 0, tzinfo=MAD)
        await orch.process_paper_document(b"img", "image/jpeg", "b1.jpg", "", now)
        await orch.process_paper_document(b"img", "image/jpeg", "b2.jpg", "", now)

        assert notify_karim.await_count == 1  # Alerted ONCE, NOT spammed on re-upload!
        assert len(await db.list_recent_school_events(event_types=("absence",))) == 1
    finally:
        await db.close()
