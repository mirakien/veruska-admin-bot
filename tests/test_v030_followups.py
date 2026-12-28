from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.db import Database
from veruska_bot.gmail_service import GmailService
from veruska_bot.models import ReplyDraftResult
from veruska_bot.scheduler import SchedulerEngine, business_days_elapsed
from veruska_bot.telegram_bot import TelegramAssistant

MAD = ZoneInfo("Europe/Madrid")


def test_business_days_elapsed_skips_weekends():
    # Mon Dec 28 -> Mon Jan 4 = 5 business days (Tue, Wed, Thu, Fri, Mon)
    start = datetime(2026, 12, 28, 10, 0, tzinfo=MAD)
    end_5 = datetime(2027, 1, 4, 11, 0, tzinfo=MAD)
    end_3 = datetime(2026, 12, 31, 11, 0, tzinfo=MAD)
    assert business_days_elapsed(start, end_5) == 5
    assert business_days_elapsed(start, end_3) == 3


async def test_gmail_has_external_reply_ignores_own_sent_messages():
    client = MagicMock()
    # Thread only contains Veruska's sent message
    client.users.return_value.threads.return_value.get.return_value.execute.return_value = {
        "messages": [
            {"id": "msg-sent-1", "labelIds": ["SENT"]},
        ]
    }
    svc = GmailService(client)
    assert await svc.has_external_reply("thr-1", "msg-sent-1") is False

    # Thread now contains CaixaBank's reply AFTER msg-sent-1
    client.users.return_value.threads.return_value.get.return_value.execute.return_value = {
        "messages": [
            {"id": "msg-sent-1", "labelIds": ["SENT"]},
            {"id": "msg-reply-2", "labelIds": ["INBOX", "UNREAD"]},
        ]
    }
    assert await svc.has_external_reply("thr-1", "msg-sent-1") is True


async def test_scheduler_followup_reminds_once_after_5_business_days_and_skips_replied(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        d_unanswered = await db.create_draft_reply(
            None, None, "gestor@caixabank.es", "Consulta tarjeta", "es", "Buenos días...", "Consulta"
        )
        d_replied = await db.create_draft_reply(
            None, None, "info@endesa.es", "Factura luz", "es", "Buenos días...", "Luz"
        )
        sent_at = datetime(2026, 12, 28, 10, 0, tzinfo=MAD).isoformat()
        await db.mark_draft_sent(d_unanswered, "m-1", "thr-caixa", sent_at)
        await db.mark_draft_sent(d_replied, "m-2", "thr-endesa", sent_at)

        async def _fake_has_reply(thread_id: str, sent_msg_id: str) -> bool:
            return thread_id == "thr-endesa"

        gmail = MagicMock(has_external_reply=AsyncMock(side_effect=_fake_has_reply))
        send_followup = AsyncMock()
        sched = SchedulerEngine(
            db, None, AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock(),
            gmail=gmail,
            send_veruska_followup=send_followup,
        )

        # Only 3 business days later -> no alert yet
        cnt_early = await sched.run_sent_email_followups(datetime(2026, 12, 31, 11, 0, tzinfo=MAD))
        assert cnt_early == 0
        assert send_followup.await_count == 0

        # 5 business days later -> CaixaBank reminded once, Endesa marked replied silently
        cnt_due = await sched.run_sent_email_followups(datetime(2027, 1, 4, 11, 0, tzinfo=MAD))
        assert cnt_due == 1
        assert send_followup.await_count == 1
        assert (await db.get_draft_reply(d_unanswered))["followup_status"] == "reminded"
        assert (await db.get_draft_reply(d_replied))["followup_status"] == "replied"

        # Running again does NOT duplicate the reminder
        cnt_again = await sched.run_sent_email_followups(datetime(2027, 1, 5, 11, 0, tzinfo=MAD))
        assert cnt_again == 0
        assert send_followup.await_count == 1
    finally:
        await db.close()


async def test_followup_callbacks_retry_and_dismiss(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        did = await db.create_draft_reply(
            "thr-caixa", "m-orig", "gestor@caixabank.es", "Consulta tarjeta", "es", "Buenos días...", "Consulta"
        )
        await db.mark_draft_sent(did, "m-1", "thr-caixa", datetime(2026, 12, 28, 10, 0, tzinfo=MAD).isoformat())

        ai = MagicMock(
            compose_formal_reply=AsyncMock(
                return_value=ReplyDraftResult(
                    target_language="es",
                    subject="Re: Consulta tarjeta",
                    body_formal="Buenos días,\n\nLes escribo de nuevo para hacer seguimiento.\n\nUn cordial saludo,\nVeruska Borda",
                    summary_es="Recordatorio educado a CaixaBank.",
                )
            )
        )
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=False, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), ai, None, MagicMock())

        # [🔁 Relanzar email] creates new follow-up draft preview in same thread
        cb_retry = MagicMock()
        cb_retry.effective_user.id = 111
        cb_retry.callback_query.data = f"fup_retry:{did}"
        cb_retry.callback_query.answer = AsyncMock()
        cb_retry.callback_query.message.reply_text = AsyncMock()
        await assistant.handle_callback(cb_retry, MagicMock(bot=MagicMock()))
        assert cb_retry.callback_query.message.reply_text.await_count == 1
        new_draft = await db.get_draft_reply(2)
        assert new_draft is not None
        assert new_draft["gmail_thread_id"] == "thr-caixa"

        # [✅ Ya respondieron] marks dismissed and deletes message
        cb_done = MagicMock()
        cb_done.effective_user.id = 111
        cb_done.callback_query.data = f"fup_done:{did}"
        cb_done.callback_query.answer = AsyncMock()
        cb_done.callback_query.message.delete = AsyncMock()
        await assistant.handle_callback(cb_done, MagicMock())
        assert (await db.get_draft_reply(did))["followup_status"] == "dismissed"
        assert cb_done.callback_query.message.delete.await_count == 1
    finally:
        await db.close()
