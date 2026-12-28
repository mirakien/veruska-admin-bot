from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.db import Database
from veruska_bot.models import EmailMessage, SchoolEventEntry, SchoolGradeEntry, TriageResult
from veruska_bot.orchestrator import AdminOrchestrator

MAD = ZoneInfo("Europe/Madrid")


async def test_esemtia_email_persists_grades_events_and_alerts_karim_safely(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        gmail = MagicMock()
        gmail.fetch_recent_messages = AsyncMock(
            side_effect=[
                [
                    EmailMessage(
                        message_id="m-esemtia-1",
                        thread_id="t1",
                        source_box="inbox",
                        sender="noreply@esemtia.com",
                        subject="Avís d'absència i notes Esemtia",
                        body_text="L'Aythana ha faltat avui. Matemàtiques: 4.0",
                    )
                ],
                [],
            ]
        )
        gmail.apply_label = AsyncMock()
        ai = MagicMock(
            analyze_email=AsyncMock(
                return_value=TriageResult(
                    classification="action_needed",
                    detected_language="ca",
                    sender_org="Esemtia",
                    category="07_Escuela_Aythana",
                    urgency="medium",
                    title_es="Aviso de ausencia y nota de Aythana",
                    summary_es="Aythana faltó hoy y sacó un 4 en Matemáticas.",
                    school_grades=[
                        SchoolGradeEntry(
                            subject="Matemàtiques",
                            grade_text="4.0",
                            grade_numeric=4.0,
                            term="1r Trimestre",
                            comment_es="Repasar divisiones.",
                        )
                    ],
                    school_events=[
                        SchoolEventEntry(
                            event_type="absence",
                            title_es="Ausencia escolar de Aythana",
                            event_date="2026-12-28",
                            summary_es="Falta sin justificar por la mañana.",
                        )
                    ],
                )
            )
        )
        drive = MagicMock(
            upload_bytes=AsyncMock(return_value=("d1", "https://d1")),
            sync_finance_sheet=AsyncMock(return_value=("s1", "https://s1")),
        )
        notify_veruska = AsyncMock()
        # Even if Karim alert raises, email processing & Veruska card MUST still succeed!
        notify_karim_school = AsyncMock(side_effect=RuntimeError("Telegram temp error"))

        orch = AdminOrchestrator(
            db=db,
            gmail=gmail,
            drive=drive,
            ai=ai,
            calendar=None,
            ha=None,
            notify_veruska=notify_veruska,
            notify_karim_school=notify_karim_school,
        )
        stats = await orch.poll_gmail_once(datetime(2026, 12, 28, 12, 0, tzinfo=MAD))
        assert stats["processed"] == 1
        assert notify_veruska.await_count == 1
        assert notify_karim_school.await_count == 1
        assert len(await db.list_school_grades()) == 1
        assert len(await db.list_recent_school_events()) == 1
    finally:
        await db.close()


async def test_silent_backfill_persists_school_data_without_spamming_karim(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        gmail = MagicMock()
        gmail.fetch_recent_messages = AsyncMock(
            side_effect=[
                [
                    EmailMessage(
                        message_id="m-old-abs",
                        thread_id="t1",
                        source_box="inbox",
                        sender="noreply@esemtia.com",
                        subject="Absència",
                        body_text="Absència",
                    )
                ],
                [],
            ]
        )
        gmail.apply_label = AsyncMock()
        ai = MagicMock(
            analyze_email=AsyncMock(
                return_value=TriageResult(
                    classification="info_archive_only",
                    sender_org="Esemtia",
                    category="07_Escuela_Aythana",
                    urgency="low",
                    title_es="Ausencia pasada",
                    summary_es="Ausencia del mes pasado.",
                    school_events=[
                        SchoolEventEntry(
                            event_type="absence",
                            title_es="Ausencia pasada",
                            event_date="2026-11-10",
                            summary_es="Justificada.",
                        )
                    ],
                )
            )
        )
        drive = MagicMock(upload_bytes=AsyncMock(return_value=("d1", "https://d1")))
        notify_karim_school = AsyncMock()
        orch = AdminOrchestrator(
            db=db,
            gmail=gmail,
            drive=drive,
            ai=ai,
            calendar=None,
            ha=None,
            notify_veruska=AsyncMock(),
            notify_karim_school=notify_karim_school,
        )
        await orch.backfill_gmail_silently(60, datetime(2026, 12, 28, 12, 0, tzinfo=MAD))
        assert len(await db.list_recent_school_events()) == 1
        assert notify_karim_school.await_count == 0
    finally:
        await db.close()


async def test_paper_bulletin_pdf_persists_grades_and_alerts_karim_on_failing_grade(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        ai = MagicMock(
            analyze_paper_document=AsyncMock(
                return_value=TriageResult(
                    classification="info_archive_only",
                    detected_language="ca",
                    sender_org="Esemtia",
                    category="07_Escuela_Aythana",
                    urgency="low",
                    title_es="Boletín 1r Trimestre Aythana",
                    summary_es="Boletín completo del primer trimestre.",
                    school_grades=[
                        SchoolGradeEntry(subject="Anglès", grade_text="NA", term="1r Trimestre", comment_es="Reforzar lectura"),
                        SchoolGradeEntry(subject="Música", grade_text="AE", term="1r Trimestre", comment_es="Excelente"),
                    ],
                )
            )
        )
        drive = MagicMock(upload_bytes=AsyncMock(return_value=("d-bul", "https://d")))
        notify_karim_school = AsyncMock()
        orch = AdminOrchestrator(
            db=db,
            gmail=MagicMock(),
            drive=drive,
            ai=ai,
            calendar=None,
            ha=None,
            notify_veruska=AsyncMock(),
            notify_karim_school=notify_karim_school,
        )
        res = await orch.process_paper_document(
            b"%PDF-1.4", "application/pdf", "boletin.pdf", "", datetime(2026, 12, 28, 12, 0, tzinfo=MAD)
        )
        assert res["grades_saved"] == 2
        assert len(await db.list_school_grades()) == 2
        assert notify_karim_school.await_count == 1
    finally:
        await db.close()
