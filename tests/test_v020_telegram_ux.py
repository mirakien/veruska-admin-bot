from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from veruska_bot.ai_engine import AIAnalysisError
from veruska_bot.db import Database
from veruska_bot.models import TriageResult
from veruska_bot.telegram_bot import TelegramAssistant, format_veruska_card


def test_format_veruska_card_html_escapes_iban_and_includes_barcelona_guide():
    triage = TriageResult(
        classification="action_needed",
        detected_language="ca",
        sender_org="Ajuntament de Barcelona <bcn>",
        category="03_Ayuntamiento_y_Generalitat",
        urgency="high",
        title_es="IBI & Aigua",
        summary_es="Pagar impuesto municipal.",
        action_es="Hacer transferencia",
        amount=210.0,
        currency="EUR",
        due_date="2027-01-10",
        iban_or_payment_ref="ES91 2100 0418 4502 0005 1332",
    )
    html_card = format_veruska_card(triage)
    assert "&lt;bcn&gt;" in html_card
    assert "<code>ES91 2100 0418 4502 0005 1332</code>" in html_card
    assert "seu.barcelona.cat" in html_card


async def test_tts_listen_button_sends_audio_and_handles_tts_error_gracefully(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        tid = await db.create_task(None, "Cuota Pepper", "Pagar cuota", "06_Facturas_y_Pagos", "high", 120.0, "EUR", "2026-12-23")
        ai = MagicMock(synthesize_speech_es=AsyncMock(side_effect=[b"RIFFWAVE", AIAnalysisError("tts down")]))
        bot = MagicMock(send_audio=AsyncMock(), send_message=AsyncMock())
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=True, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), ai, None, MagicMock())

        cb = MagicMock()
        cb.effective_user.id = 111
        cb.callback_query.data = f"tts:{tid}"
        cb.callback_query.answer = AsyncMock()
        await assistant.handle_callback(cb, MagicMock(bot=bot))
        assert bot.send_audio.await_count == 1

        # Second tap hits AIAnalysisError -> polite fallback, no crash
        await assistant.handle_callback(cb, MagicMock(bot=bot))
        assert bot.send_message.await_count == 1
    finally:
        await db.close()


async def test_scan_command_is_karim_only_and_pendientes_has_inline_buttons(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        doc_id = await db.create_document(
            "email", "06_Facturas_y_Pagos", "Cuota Pepper", "Pepper", "2026-12-23",
            120.0, "EUR", "2026-12-23", "ES91 2100 0418", "d1", None, "Cuota", "Pepper",
        )
        await db.create_task(doc_id, "Cuota Pepper", "Pagar", "06_Facturas_y_Pagos", "high", 120.0, "EUR", "2026-12-23")
        orch = MagicMock(backfill_gmail_silently=AsyncMock(return_value={"archived": 12, "tasks_created": 3, "expiries_found": 1, "errors": 0}))
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=True, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, orch)

        # Veruska cannot run /scan
        u_ver = MagicMock()
        u_ver.effective_user.id = 111
        u_ver.message.reply_text = AsyncMock()
        await assistant.cmd_scan(u_ver, MagicMock(args=["60"]))
        assert orch.backfill_gmail_silently.await_count == 0

        # Karim runs /scan 60
        u_kar = MagicMock()
        u_kar.effective_user.id = 222
        u_kar.message.reply_text = AsyncMock()
        await assistant.cmd_scan(u_kar, MagicMock(args=["60"]))
        assert orch.backfill_gmail_silently.await_count == 1

        # /pendientes sends card with inline buttons and clickable <code> IBAN
        u_pend = MagicMock()
        u_pend.effective_user.id = 111
        u_pend.message.reply_text = AsyncMock()
        await assistant.cmd_pendientes(u_pend, MagicMock())
        assert u_pend.message.reply_text.await_count >= 1
        last_call = u_pend.message.reply_text.call_args
        assert "<code>ES91 2100 0418</code>" in last_call.args[0]
        assert last_call.kwargs.get("reply_markup") is not None
    finally:
        await db.close()
