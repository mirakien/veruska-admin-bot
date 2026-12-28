from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.barcelona_guide import lookup_barcelona_guide
from veruska_bot.db import Database
from veruska_bot.drive_archiver import DriveArchiver
from veruska_bot.models import EmailMessage, TriageResult
from veruska_bot.orchestrator import AdminOrchestrator
from veruska_bot.scheduler import SchedulerEngine
from veruska_bot.telegram_bot import TelegramAssistant

MAD = ZoneInfo("Europe/Madrid")


def test_fix_3_barcelona_guide_no_false_positive_on_tienes_or_tienda():
    assert lookup_barcelona_guide("Pepper", "Tienes pendiente tu cuota de financiación") is None
    assert lookup_barcelona_guide("Endesa", "Siguiente factura disponible en tienda") is None
    assert lookup_barcelona_guide("Policía", "Renovación de TIE en Barcelona") is not None
    assert lookup_barcelona_guide("CatSalut", "Cita en el CAP") is not None


async def test_fix_2_drive_sheet_formula_injection_and_404_recreate():
    client = MagicMock()
    client.files.return_value.list.return_value.execute.return_value = {"files": [{"id": "root-id"}]}
    # Simulate stale/deleted file ID failing on update -> recreates cleanly!
    client.files.return_value.update.return_value.execute.side_effect = RuntimeError("404 File not found")
    client.files.return_value.create.return_value.execute.return_value = {
        "id": "sheet-new",
        "webViewLink": "https://docs.google.com/spreadsheets/d/sheet-new",
    }
    archiver = DriveArchiver(client)
    rows = [
        {
            "doc_date": "2026-12-28",
            "sender_org": "=HYPERLINK(\"http://evil\")",
            "title_es": "+SUM(A1:A9)",
            "category": "06_Facturas_y_Pagos",
            "amount": 50.0,
            "currency": "EUR",
            "due_date": "2027-01-05",
            "status": "pending",
            "iban_or_ref": "-ES91",
        }
    ]
    fid, _ = await archiver.sync_finance_sheet(rows, existing_file_id="deleted-sheet-id")
    assert fid == "sheet-new"
    # Verify CSV media neutralized formula prefixes
    media = client.files.return_value.create.call_args.kwargs["media_body"]
    raw_csv = media._fd.getvalue().decode("utf-8-sig")
    assert "'=HYPERLINK" in raw_csv
    assert "'+SUM" in raw_csv
    assert "'-ES91" in raw_csv


async def test_fix_4_prep_reminder_only_fires_on_prep_day_and_silent_backfill_suppresses_old_overdue_burst(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        # Appointment on Jan 15 -> prep_reminder due Jan 14
        await db.create_task(
            None, "Preparar papeles: Cita CAP", "Mañana tienes Cita CAP",
            "01_Salud_y_Seguros", "medium", None, None, "2027-01-14",
            task_kind="prep_reminder",
        )
        n_ver = AsyncMock()
        sched = SchedulerEngine(db, None, n_ver, AsyncMock(), AsyncMock(), AsyncMock())
        # 5 days before prep_date (Jan 9) -> MUST NOT fire D-7 or D-3 saying "Mañana tienes..."
        await sched.run_reminder_and_escalation_tick(datetime(2027, 1, 9, 10, 0, tzinfo=MAD))
        assert n_ver.await_count == 0
        # On prep_date (Jan 14) -> fires D0 once!
        await sched.run_reminder_and_escalation_tick(datetime(2027, 1, 14, 10, 0, tzinfo=MAD))
        assert n_ver.await_count == 1
        assert n_ver.call_args.kwargs["stage"] == "D0"

        # Silent backfill of an already-overdue historical bill must NOT trigger immediate OVERDUE burst 5 min later
        gmail = MagicMock()
        gmail.fetch_recent_messages = AsyncMock(
            side_effect=[
                [EmailMessage(message_id="old-1", thread_id="t1", source_box="inbox", sender="a@pepper.es", subject="Recibo", body_text="100 EUR")],
                [],
            ]
        )
        gmail.apply_label = AsyncMock()
        ai = MagicMock(
            analyze_email=AsyncMock(
                return_value=TriageResult(
                    classification="action_needed", detected_language="es", sender_org="Pepper",
                    category="06_Facturas_y_Pagos", urgency="high", title_es="Viejo recibo",
                    summary_es="Pendiente", amount=100.0, currency="EUR", due_date="2026-11-15",
                )
            )
        )
        drive = MagicMock(
            upload_bytes=AsyncMock(return_value=("d1", "https://d1")),
            sync_finance_sheet=AsyncMock(return_value=("s1", "https://s1")),
        )
        orch = AdminOrchestrator(db=db, gmail=gmail, drive=drive, ai=ai, calendar=None, ha=None, notify_veruska=AsyncMock())
        await orch.backfill_gmail_silently(60, datetime(2026, 12, 28, 10, 0, tzinfo=MAD))

        n_ver2, n_kar2 = AsyncMock(), AsyncMock()
        sched2 = SchedulerEngine(db, None, n_ver2, n_kar2, AsyncMock(), AsyncMock())
        await sched2.run_reminder_and_escalation_tick(datetime(2026, 12, 28, 10, 5, tzinfo=MAD))
        assert n_ver2.await_count == 0
        assert n_kar2.await_count == 0
    finally:
        await db.close()


async def test_fix_5_6_8_tts_send_error_scan_error_explain_guide_and_morning_urgency_order(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        # Morning brief urgency ordering: critical MUST come before medium/low
        await db.create_task(None, "Low task", "d", "10_Otros_Documentos", "low", None, None, "2026-12-28")
        await db.create_task(None, "Critical task", "d", "02_Hacienda_e_Impuestos", "critical", None, None, "2026-12-28")
        items = await db.get_morning_brief_items("2026-12-28")
        assert items[0]["title_es"] == "Critical task"

        # Explain appends Barcelona guide
        doc_id = await db.create_document(
            "email", "03_Ayuntamiento_y_Generalitat", "Padrón", "Ajuntament de Barcelona",
            "2026-12-28", None, None, None, None, "d1", None, "Padrón", "Ajuntament de Barcelona padrón",
        )
        tid = await db.create_task(doc_id, "Trámite Padrón", "Llevar NIE", "03_Ayuntamiento_y_Generalitat", "medium", None, None, None)

        ai = MagicMock(
            explain_more=AsyncMock(return_value="Paso 1: lleva tu NIE."),
            synthesize_speech_es=AsyncMock(return_value=b"RIFFWAVE"),
        )
        bot = MagicMock(
            send_message=AsyncMock(),
            send_audio=AsyncMock(side_effect=RuntimeError("Telegram audio 400")),
        )
        orch = MagicMock(backfill_gmail_silently=AsyncMock(side_effect=RuntimeError("Gmail down")))
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=True, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), ai, None, orch)

        # explain includes official URL
        cb_exp = MagicMock()
        cb_exp.effective_user.id = 111
        cb_exp.callback_query.data = f"explain:{tid}"
        cb_exp.callback_query.answer = AsyncMock()
        await assistant.handle_callback(cb_exp, MagicMock(bot=bot))
        assert "seu.barcelona.cat" in bot.send_message.call_args.kwargs["text"]

        # tts catches Telegram send_audio failure gracefully
        cb_tts = MagicMock()
        cb_tts.effective_user.id = 111
        cb_tts.callback_query.data = f"tts:{tid}"
        cb_tts.callback_query.answer = AsyncMock()
        await assistant.handle_callback(cb_tts, MagicMock(bot=bot))
        assert bot.send_message.await_count == 2  # fallback sent!

        # /scan catches failure and reports to Karim
        u_kar = MagicMock()
        u_kar.effective_user.id = 222
        u_kar.message.reply_text = AsyncMock()
        await assistant.cmd_scan(u_kar, MagicMock(args=["30"]))
        assert any("erreur" in c.args[0].lower() or "échec" in c.args[0].lower() for c in u_kar.message.reply_text.call_args_list)
    finally:
        await db.close()
