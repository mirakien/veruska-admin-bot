from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from veruska_bot.db import Database
from veruska_bot.gmail_service import GmailService
from veruska_bot.models import ChatIntentResult, ReplyDraftResult
from veruska_bot.telegram_bot import TelegramAssistant, build_draft_keyboard


async def test_explicit_email_in_message_immediately_enables_send_button(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        ai = MagicMock(
            understand_chat_or_voice=AsyncMock(
                return_value=ChatIntentResult(
                    intent="draft_reply",
                    recipient_query="gestor@caixabank.es",
                    draft_instruction="Pregunta por mi tarjeta",
                    reply_es="Preparo el correo.",
                )
            ),
            compose_formal_reply=AsyncMock(
                return_value=ReplyDraftResult(
                    target_language="es",
                    subject="Consulta tarjeta",
                    body_formal="Buenos días,\n\n¿Cómo va mi tarjeta?\n\nUn cordial saludo,\nVeruska Borda",
                    summary_es="Preguntas por tu tarjeta.",
                )
            ),
        )
        # Never emailed before -> both DB and Gmail search return None
        gmail = MagicMock(search_sender_by_query=AsyncMock(return_value=None))
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=False, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, gmail, MagicMock(), ai, None, MagicMock())
        u = MagicMock()
        u.effective_user.id = 111
        u.message.text = "Envía un correo a gestor@caixabank.es preguntando por mi tarjeta"
        u.message.reply_text = AsyncMock()

        await assistant.handle_text(u, MagicMock(bot=MagicMock()))

        draft = await db.get_draft_reply(1)
        assert draft is not None
        assert draft["to_email"] == "gestor@caixabank.es"
        kb = u.message.reply_text.call_args.kwargs["reply_markup"]
        callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        assert "send:1" in callbacks
    finally:
        await db.close()


async def test_gmail_search_sender_finds_to_header_on_sent_emails():
    client = MagicMock()
    client.users.return_value.messages.return_value.list.return_value.execute.return_value = {
        "messages": [{"id": "m-sent-1"}]
    }
    client.users.return_value.messages.return_value.get.return_value.execute.return_value = {
        "id": "m-sent-1",
        "labelIds": ["SENT"],
        "payload": {
            "headers": [
                {"name": "From", "value": "Veruska <veruska@example.com>"},
                {"name": "To", "value": "Gestor Caixa <gestor@caixabank.es>"},
            ]
        },
    }
    svc = GmailService(client)
    found = await svc.search_sender_by_query("CaixaBank")
    assert found == "gestor@caixabank.es"


async def test_missing_email_offers_set_to_button_and_unlocks_send(tmp_path: Path):
    kb = build_draft_keyboard(draft_id=5, has_email=False)
    callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row]
    assert "set_to:5" in callbacks

    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        did = await db.create_draft_reply(
            None, None, None, "Consulta", "es", "Buenos días,\n\nHola.", "Saludo"
        )
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=False, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, MagicMock())

        # Tap [📧 Poner email]
        cb = MagicMock()
        cb.effective_user.id = 111
        cb.callback_query.data = f"set_to:{did}"
        cb.callback_query.answer = AsyncMock()
        bot = MagicMock(send_message=AsyncMock())
        await assistant.handle_callback(cb, MagicMock(bot=bot))
        assert bot.send_message.await_count == 1

        # User replies with email address -> draft updated + preview now has send:<did>!
        u_mail = MagicMock()
        u_mail.effective_user.id = 111
        u_mail.message.text = "es para oficina@caixabank.es"
        u_mail.message.reply_text = AsyncMock()
        await assistant.handle_text(u_mail, MagicMock(bot=bot))

        updated = await db.get_draft_reply(did)
        assert updated is not None and updated["to_email"] == "oficina@caixabank.es"
        kb2 = u_mail.message.reply_text.call_args.kwargs["reply_markup"]
        cb2 = [btn.callback_data for row in kb2.inline_keyboard for btn in row]
        assert f"send:{did}" in cb2
    finally:
        await db.close()
