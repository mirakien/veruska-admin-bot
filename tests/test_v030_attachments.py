import base64
import email as email_stdlib
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from veruska_bot.db import Database
from veruska_bot.gmail_service import GmailService
from veruska_bot.models import Attachment, ChatIntentResult, ReplyDraftResult
from veruska_bot.telegram_bot import TelegramAssistant


def test_build_raw_mime_attaches_pdf_alongside_multipart_html_and_plain():
    att = Attachment(filename="NIE_Veruska.pdf", mime_type="application/pdf", data=b"%PDF-1.4 sample")
    raw = GmailService._build_raw_mime(
        "info@caixabank.es",
        "Envío de documentación",
        "Buenos días,\n\nAdjunto mi NIE.\n\nUn cordial saludo,\nVeruska Borda",
        attachments=[att],
    )
    parsed = email_stdlib.message_from_bytes(base64.urlsafe_b64decode(raw))
    types_list = [p.get_content_type() for p in parsed.walk() if not p.is_multipart()]
    filenames = [p.get_filename() for p in parsed.walk() if p.get_filename()]
    assert "text/plain" in types_list
    assert "text/html" in types_list
    assert "application/pdf" in types_list
    assert "NIE_Veruska.pdf" in filenames


async def test_draft_with_drive_attachments_warns_missing_and_sends_found_pdf(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        doc_id = await db.create_document(
            "photo",
            "00_Documentos_Importantes",
            "NIE Veruska",
            "Policía",
            "2026-12-28",
            None,
            None,
            None,
            None,
            "drv-nie-1",
            None,
            "Tarjeta NIE",
            "NIE tarjeta identidad extranjería Veruska",
        )

        ai = MagicMock(
            understand_chat_or_voice=AsyncMock(
                return_value=ChatIntentResult(
                    intent="draft_reply",
                    recipient_query="CaixaBank",
                    draft_instruction="Envía mi NIE y el padrón",
                    attachment_queries=["NIE", "padron_inexistente"],
                    reply_es="Preparo el correo.",
                )
            ),
            compose_formal_reply=AsyncMock(
                return_value=ReplyDraftResult(
                    target_language="es",
                    subject="Envío de NIE",
                    body_formal="Buenos días,\n\nAdjunto mi NIE.\n\nUn cordial saludo,\nVeruska Borda",
                    summary_es="Envías tu NIE a CaixaBank.",
                )
            ),
        )
        gmail = MagicMock(
            search_sender_by_query=AsyncMock(return_value="gestor@caixabank.es"),
            send_email=AsyncMock(return_value="sent-42"),
        )
        drive = MagicMock(
            download_bytes=AsyncMock(return_value=(b"%PDF-1.4 nie", "NIE_Veruska.pdf", "application/pdf"))
        )
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            enable_voice_replies=False,
            is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, gmail, drive, ai, None, MagicMock())

        u_txt = MagicMock()
        u_txt.effective_user.id = 111
        u_txt.message.text = "Responde a CaixaBank y adjunta mi NIE y el padrón"
        u_txt.message.reply_text = AsyncMock()
        await assistant.handle_text(u_txt, MagicMock(bot=MagicMock()))

        preview_text = u_txt.message.reply_text.call_args.args[0]
        assert "📎" in preview_text
        assert "NIE Veruska" in preview_text
        assert "padron_inexistente" in preview_text

        # Find the created draft and tap [📤 Enviar email]
        draft = await db.get_draft_reply(1)
        assert draft is not None
        assert str(doc_id) in str(draft.get("attachment_doc_ids"))

        cb = MagicMock()
        cb.effective_user.id = 111
        cb.callback_query.data = "send:1"
        cb.callback_query.answer = AsyncMock()
        cb.callback_query.edit_message_text = AsyncMock()
        await assistant.handle_callback(cb, MagicMock())

        assert drive.download_bytes.await_count == 1
        sent_attachments = gmail.send_email.call_args.kwargs.get("attachments") or []
        assert len(sent_attachments) == 1
        assert sent_attachments[0].filename == "NIE_Veruska.pdf"
    finally:
        await db.close()
