from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.ai_engine import AIAnalysisError
from veruska_bot.db import Database
from veruska_bot.models import CalendarEventData, EmailMessage, TriageResult
from veruska_bot.orchestrator import AdminOrchestrator

MAD = ZoneInfo("Europe/Madrid")


async def test_trash_branching_phishing_silent_info_silent_action_rescued(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        gmail = MagicMock()
        gmail.fetch_recent_messages = AsyncMock(
            side_effect=[
                [],  # inbox
                [
                    EmailMessage(
                        message_id="tr-phish",
                        thread_id="t1",
                        source_box="trash",
                        sender="fake@correos-x.ru",
                        subject="Paquete",
                        body_text="Click",
                    ),
                    EmailMessage(
                        message_id="tr-info",
                        thread_id="t2",
                        source_box="trash",
                        sender="agua@agbar.es",
                        subject="Recibo pagado",
                        body_text="Pagado",
                    ),
                    EmailMessage(
                        message_id="tr-act",
                        thread_id="t3",
                        source_box="trash",
                        sender="atc@gencat.cat",
                        subject="Deute pendent",
                        body_text="Pagar demà",
                    ),
                ],
            ]
        )
        gmail.recover_from_trash_to_archive = AsyncMock()
        gmail.apply_label = AsyncMock()

        ai = MagicMock()
        ai.analyze_email = AsyncMock(
            side_effect=[
                TriageResult(
                    classification="phishing_warning",
                    detected_language="es",
                    sender_org="Fake",
                    category="10_Otros_Documentos",
                    urgency="high",
                    title_es="Estafa",
                    summary_es="Phishing",
                ),
                TriageResult(
                    classification="info_archive_only",
                    detected_language="es",
                    sender_org="Agbar",
                    category="05_Vivienda_y_Suministros",
                    urgency="low",
                    title_es="Recibo agua",
                    summary_es="Ya pagado",
                ),
                TriageResult(
                    classification="action_needed",
                    detected_language="ca",
                    sender_org="ATC",
                    category="02_Hacienda_e_Impuestos",
                    urgency="high",
                    title_es="Impuesto ATC",
                    summary_es="Hay que pagar",
                    action_es="Pagar",
                    due_date="2026-12-28",
                ),
            ]
        )

        drive = MagicMock()
        drive.upload_bytes = AsyncMock(return_value=("drv-1", "https://drive/1"))
        ha = MagicMock()
        ha.add_urgent_todo = AsyncMock(return_value="ha-uid-1")
        notify_veruska = AsyncMock()

        orch = AdminOrchestrator(
            db=db,
            gmail=gmail,
            drive=drive,
            ai=ai,
            calendar=None,
            ha=ha,
            notify_veruska=notify_veruska,
            lookback_days=7,
        )
        await orch.poll_gmail_once(datetime(2026, 12, 27, 11, 0, tzinfo=MAD))

        # Phishing left in Trash; info & action rescued from Trash
        recovered_ids = [c.args[0] for c in gmail.recover_from_trash_to_archive.call_args_list]
        assert recovered_ids == ["tr-info", "tr-act"]
        # Only action_needed alerts Veruska immediately (and marked rescued_from_trash=True)
        assert notify_veruska.await_count == 1
        assert notify_veruska.call_args.kwargs["rescued_from_trash"] is True
        # Urgent action synced to HA todo
        assert ha.add_urgent_todo.await_count == 1
        # Short-notice urgent task gets 6h daytime grace_until
        tasks = await db.list_active_tasks()
        assert len(tasks) == 1 and tasks[0]["grace_until"] is not None
    finally:
        await db.close()


async def test_ai_error_on_one_email_does_not_block_next_and_paper_doc_works(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        gmail = MagicMock()
        gmail.fetch_recent_messages = AsyncMock(
            side_effect=[
                [
                    EmailMessage(message_id="bad-1", thread_id="t1", source_box="inbox", sender="a@b.es", subject="Bad", body_text="x"),
                    EmailMessage(message_id="good-2", thread_id="t2", source_box="inbox", sender="cap@catsalut.cat", subject="Cita", body_text="Demà"),
                ],
                [],
            ]
        )
        gmail.apply_label = AsyncMock()
        ai = MagicMock()
        ai.analyze_email = AsyncMock(
            side_effect=[
                AIAnalysisError("bad json"),
                TriageResult(
                    classification="appointment",
                    detected_language="ca",
                    sender_org="CatSalut",
                    category="01_Salud_y_Seguros",
                    urgency="medium",
                    title_es="Cita médico",
                    summary_es="Tienes cita en el CAP.",
                    calendar_event=CalendarEventData(title="Cita CAP", start_iso="2027-01-05T09:30:00+01:00"),
                ),
            ]
        )
        ai.analyze_paper_document = AsyncMock(
            return_value=TriageResult(
                classification="action_needed",
                detected_language="ca",
                sender_org="Ajuntament",
                category="03_Ayuntamiento_y_Generalitat",
                urgency="medium",
                title_es="Carta Ajuntament",
                summary_es="Trámite de padrón.",
                action_es="Llevar NIE",
            )
        )
        drive = MagicMock(upload_bytes=AsyncMock(return_value=("drv-2", "https://drive/2")))
        cal = MagicMock(create_event_if_new=AsyncMock(return_value="evt-1"))
        notify = AsyncMock()

        orch = AdminOrchestrator(db=db, gmail=gmail, drive=drive, ai=ai, calendar=cal, ha=None, notify_veruska=notify)
        res = await orch.poll_gmail_once(datetime(2026, 12, 27, 11, 0, tzinfo=MAD))
        assert res["errors"] == 1 and res["processed"] == 1
        assert cal.create_event_if_new.await_count == 1
        assert notify.await_count == 1

        paper = await orch.process_paper_document(b"%PDF-1.4", "application/pdf", "carta.pdf", "Qué es esto?", datetime(2026, 12, 27, 12, 0, tzinfo=MAD))
        assert paper["task_id"] is not None
        assert paper["document_id"] is not None
    finally:
        await db.close()
