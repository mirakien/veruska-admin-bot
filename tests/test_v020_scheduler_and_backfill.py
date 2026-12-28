from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.db import Database
from veruska_bot.models import CalendarEventData, EmailMessage, TriageResult
from veruska_bot.orchestrator import AdminOrchestrator
from veruska_bot.scheduler import SchedulerEngine

MAD = ZoneInfo("Europe/Madrid")


async def test_morning_brief_silent_on_calm_days_and_fires_once_on_active_day(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        send_morning = AsyncMock()
        sched = SchedulerEngine(
            db, None, AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock(),
            send_veruska_morning=send_morning, enable_morning_brief=True,
        )
        # Calm day (no tasks due today or overdue) -> returns False
        assert await sched.run_morning_brief_if_due(datetime(2026, 12, 28, 9, 35, tzinfo=MAD)) is False
        assert send_morning.await_count == 0

        # Add task due today -> fires once at 09:35, never twice same day
        await db.create_task(None, "Cita CAP", "Ir al CAP", "01_Salud_y_Seguros", "medium", None, None, "2026-12-28")
        assert await sched.run_morning_brief_if_due(datetime(2026, 12, 28, 9, 10, tzinfo=MAD)) is False  # before 09:30
        assert await sched.run_morning_brief_if_due(datetime(2026, 12, 28, 9, 35, tzinfo=MAD)) is True
        assert await sched.run_morning_brief_if_due(datetime(2026, 12, 28, 10, 0, tzinfo=MAD)) is False
        assert send_morning.await_count == 1
    finally:
        await db.close()


async def test_expiry_alerts_fire_at_60_30_7_days_idempotently(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.create_document(
            "photo", "00_Documentos_Importantes", "TIE Veruska", "Policía Nacional",
            "2026-12-28", None, None, None, None, "drv-tie", None, "TIE", "TIE",
            expiry_date="2027-02-20",
        )
        send_exp = AsyncMock()
        sched = SchedulerEngine(
            db, None, AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock(),
            send_veruska_expiry=send_exp,
        )
        # 54 days left -> triggers EXP-60 once
        assert await sched.run_expiry_alerts(datetime(2026, 12, 28, 11, 0, tzinfo=MAD)) == 1
        assert await sched.run_expiry_alerts(datetime(2026, 12, 28, 12, 0, tzinfo=MAD)) == 0
        assert send_exp.call_args.kwargs["stage"] == "EXP-60"
    finally:
        await db.close()


async def test_silent_backfill_archives_without_spamming_veruska_and_creates_eve_prep(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        gmail = MagicMock()
        gmail.fetch_recent_messages = AsyncMock(
            side_effect=[
                [
                    EmailMessage(message_id="old-bill", thread_id="t1", source_box="inbox", sender="cobros@pepper.es", subject="Recibo", body_text="120 EUR"),
                    EmailMessage(message_id="appt-1", thread_id="t2", source_box="inbox", sender="cap@catsalut.cat", subject="Cita", body_text="Cita 15/01"),
                ],
                [],
            ]
        )
        gmail.apply_label = AsyncMock()

        ai = MagicMock()
        ai.analyze_email = AsyncMock(
            side_effect=[
                TriageResult(
                    classification="action_needed", detected_language="es", sender_org="Pepper",
                    category="06_Facturas_y_Pagos", urgency="high", title_es="Cuota Pepper",
                    summary_es="Cuota pendiente", amount=120.0, currency="EUR", due_date="2026-12-20",
                ),
                TriageResult(
                    classification="appointment", detected_language="ca", sender_org="CatSalut",
                    category="01_Salud_y_Seguros", urgency="medium", title_es="Cita CAP",
                    summary_es="Visita médica", due_date="2027-01-15",
                    calendar_event=CalendarEventData(title="Cita CAP", start_iso="2027-01-15T10:00:00+01:00"),
                ),
            ]
        )
        drive = MagicMock(
            upload_bytes=AsyncMock(return_value=("drv-x", "https://drive/x")),
            sync_finance_sheet=AsyncMock(return_value=("sheet-1", "https://docs/sheet-1")),
        )
        ha = MagicMock(
            add_urgent_todo=AsyncMock(return_value="ha-u1"),
            publish_dashboard_sensors=AsyncMock(return_value=True),
        )
        notify_veruska = AsyncMock()
        orch = AdminOrchestrator(db=db, gmail=gmail, drive=drive, ai=ai, calendar=None, ha=ha, notify_veruska=notify_veruska)

        summary = await orch.backfill_gmail_silently(lookback_days=60, now=datetime(2026, 12, 28, 11, 0, tzinfo=MAD))
        # Silent backfill MUST NOT send individual messages to Veruska!
        assert notify_veruska.await_count == 0
        assert summary["archived"] == 2
        assert summary["tasks_created"] >= 2
        # Eve prep reminder created for 2027-01-14 (day before 2027-01-15 CatSalut appointment)
        tasks = await db.list_active_tasks()
        prep_tasks = [t for t in tasks if t["task_kind"] == "prep_reminder"]
        assert len(prep_tasks) == 1 and prep_tasks[0]["due_date"] == "2027-01-14"
        assert drive.sync_finance_sheet.await_count == 1
        assert ha.publish_dashboard_sensors.await_count == 1
    finally:
        await db.close()
