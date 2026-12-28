from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from veruska_bot.db import Database
from veruska_bot.telegram_bot import TelegramAssistant, build_veruska_task_keyboard


def test_callback_data_stays_well_under_telegram_64_byte_limit():
    kb = build_veruska_task_keyboard(task_id=999999, can_reply=True)
    for row in kb.inline_keyboard:
        for btn in row:
            assert len(btn.callback_data.encode("utf-8")) <= 64


async def test_unauthorized_user_is_silently_ignored(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(
            settings=settings,
            db=db,
            gmail=MagicMock(),
            drive=MagicMock(),
            ai=MagicMock(),
            ha=None,
            orchestrator=MagicMock(),
        )
        update = MagicMock()
        update.effective_user.id = 999999
        update.message.reply_text = AsyncMock()
        await assistant.handle_text(update, MagicMock())
        assert update.message.reply_text.await_count == 0
    finally:
        await db.close()


async def test_stale_done_tap_and_karim_takeover_and_pdf_attachment(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        doc_id = await db.create_document(
            "email",
            "06_Facturas_y_Pagos",
            "Factura",
            "Endesa",
            "2026-12-27",
            80.0,
            "EUR",
            "2026-12-29",
            None,
            "drv-99",
            None,
            "Luz",
            "Endesa luz",
        )
        tid = await db.create_task(
            doc_id,
            "Pagar luz",
            "80 EUR",
            "06_Facturas_y_Pagos",
            "high",
            80.0,
            "EUR",
            "2026-12-29",
            ha_todo_uid="ha-1",
        )

        ha = MagicMock(complete_todo=AsyncMock(return_value=True))
        drive = MagicMock(
            download_bytes=AsyncMock(return_value=(b"%PDF-1.4", "factura.pdf", "application/pdf"))
        )
        bot = MagicMock(send_message=AsyncMock(), send_document=AsyncMock())
        ctx = MagicMock(bot=bot)
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            is_authorized_user=lambda cid: cid in (111, 222),
        )

        assistant = TelegramAssistant(
            settings=settings,
            db=db,
            gmail=MagicMock(),
            drive=drive,
            ai=MagicMock(),
            ha=ha,
            orchestrator=MagicMock(),
        )

        # Karim clicks [Je m'en occupe]
        cb_karim = MagicMock()
        cb_karim.effective_user.id = 222
        cb_karim.callback_query.data = f"k_take:{tid}"
        cb_karim.callback_query.answer = AsyncMock()
        cb_karim.callback_query.message.delete = AsyncMock()
        cb_karim.callback_query.edit_message_text = AsyncMock()
        cb_karim.callback_query.edit_message_reply_markup = AsyncMock()
        await assistant.handle_callback(cb_karim, ctx)

        task = await db.get_task(tid)
        assert task["status"] == "handled_by_karim"
        assert ha.complete_todo.await_count == 1
        assert cb_karim.callback_query.message.delete.await_count == 1
        assert "Karim" in bot.send_message.call_args.kwargs["text"]

        # Stale tap by Veruska on already-handled task replies politely without error and cleans up message
        cb_ver = MagicMock()
        cb_ver.effective_user.id = 111
        cb_ver.callback_query.data = f"done:{tid}"
        cb_ver.callback_query.answer = AsyncMock()
        cb_ver.callback_query.message.delete = AsyncMock()
        cb_ver.callback_query.edit_message_reply_markup = AsyncMock()
        await assistant.handle_callback(cb_ver, ctx)
        ans = cb_ver.callback_query.answer.call_args.args[0].lower()
        assert "hecha" in ans or "encarga" in ans
        assert cb_ver.callback_query.message.delete.await_count == 1

        # Karim clicks [Voir le document] -> receives Telegram attachment, not Drive link
        cb_doc = MagicMock()
        cb_doc.effective_user.id = 222
        cb_doc.callback_query.data = f"k_doc:{doc_id}"
        cb_doc.callback_query.answer = AsyncMock()
        await assistant.handle_callback(cb_doc, ctx)
        assert bot.send_document.await_count == 1
    finally:
        await db.close()


async def test_reply_send_requires_explicit_send_button_tap(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        did = await db.create_draft_reply(
            gmail_thread_id="thr-1",
            gmail_message_id="msg-1",
            to_email="atc@gencat.cat",
            subject="Re: IBI",
            target_language="ca",
            body_formal="Benvolguts, sol·licito ajornament.",
            summary_es="Pides un aplazamiento.",
        )
        gmail = MagicMock(send_email=AsyncMock(return_value="sent-77"))
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(
            settings=settings,
            db=db,
            gmail=gmail,
            drive=MagicMock(),
            ai=MagicMock(),
            ha=None,
            orchestrator=MagicMock(),
        )
        cb = MagicMock()
        cb.effective_user.id = 111
        cb.callback_query.data = f"send:{did}"
        cb.callback_query.answer = AsyncMock()
        cb.callback_query.edit_message_text = AsyncMock()
        await assistant.handle_callback(cb, MagicMock())
        assert gmail.send_email.await_count == 1
        draft = await db.get_draft_reply(did)
        assert draft["status"] == "sent"
    finally:
        await db.close()


async def test_pendientes_uses_spaced_visual_emoji_layout_and_overdue_badge(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.create_task(
            None,
            "Cuota Pepper",
            "Pagar cuota",
            "06_Facturas_y_Pagos",
            "high",
            125.5,
            "EUR",
            "2026-12-23",
        )
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, MagicMock())
        update = MagicMock()
        update.effective_user.id = 111
        update.message.reply_text = AsyncMock()
        await assistant.cmd_pendientes(update, MagicMock())
        sent_text = update.message.reply_text.call_args.args[0]
        assert "🔴" in sent_text
        assert "💰" in sent_text
        assert "⏳" in sent_text
        assert "\n\n" in sent_text
    finally:
        await db.close()


async def test_done_button_deletes_message_and_falls_back_to_edit_if_older_than_48h(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        tid1 = await db.create_task(None, "Pagar Pepper", "41.88 EUR", "06_Facturas_y_Pagos", "high", 41.88, "EUR", "2026-12-23")
        tid2 = await db.create_task(None, "Renovar seguro", "120 EUR", "01_Salud_y_Seguros", "medium", 120.0, "EUR", "2027-01-10")
        orch = MagicMock(refresh_dashboards=AsyncMock())
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, orch)

        # Case 1: Normal done tap deletes the card message cleanly
        cb1 = MagicMock()
        cb1.effective_user.id = 111
        cb1.callback_query.data = f"done:{tid1}"
        cb1.callback_query.answer = AsyncMock()
        cb1.callback_query.message.delete = AsyncMock()
        cb1.callback_query.edit_message_text = AsyncMock()
        await assistant.handle_callback(cb1, MagicMock())
        assert (await db.get_task(tid1))["status"] == "done"
        assert cb1.callback_query.message.delete.await_count == 1
        assert orch.refresh_dashboards.await_count == 1

        # Case 2: Telegram forbids deleting (>48h old) -> graceful fallback to compact "✅ Hecho" text
        cb2 = MagicMock()
        cb2.effective_user.id = 111
        cb2.callback_query.data = f"done:{tid2}"
        cb2.callback_query.answer = AsyncMock()
        cb2.callback_query.message.delete = AsyncMock(side_effect=RuntimeError("Message can't be deleted"))
        cb2.callback_query.edit_message_text = AsyncMock()
        await assistant.handle_callback(cb2, MagicMock())
        assert (await db.get_task(tid2))["status"] == "done"
        assert cb2.callback_query.edit_message_text.await_count == 1
        edited_text = cb2.callback_query.edit_message_text.call_args.args[0]
        assert "✅" in edited_text
        assert "Renovar seguro" in edited_text
    finally:
        await db.close()


def test_telegram_application_enables_concurrent_updates():
    from veruska_bot.main import build_telegram_application

    app = build_telegram_application("123456:TESTTOKEN")
    assert bool(app.concurrent_updates) is True


async def test_draft_preview_uses_clean_html_blockquote(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, MagicMock())
        msg = MagicMock(reply_text=AsyncMock())
        await assistant._send_draft_preview(
            msg,
            draft_id=7,
            to_email="info@caixabank.es",
            subject="Consulta <cuenta>",
            body_formal="Estimado equipo,\n\nLes escribo por mi cuenta.\n\nUn cordial saludo,\nVeruska Borda",
            summary_es="Pides información sobre tu cuenta.",
        )
        assert msg.reply_text.call_args.kwargs.get("parse_mode") == "HTML"
        preview = msg.reply_text.call_args.args[0]
        assert "<blockquote>" in preview
        assert "&lt;cuenta&gt;" in preview
        assert "Veruska Borda" in preview
    finally:
        await db.close()
