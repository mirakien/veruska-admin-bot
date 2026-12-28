from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from veruska_bot.db import Database
from veruska_bot.models import SchoolEventEntry, SchoolGradeEntry
from veruska_bot.telegram_bot import TelegramAssistant


async def test_cmd_notas_renders_emoji_badges_and_html_escapes_comments(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.upsert_school_grades(
            1,
            [
                SchoolGradeEntry(subject="Català", grade_text="AE", grade_numeric=9.5, term="1r Trimestre", comment_es="Excelente <ritmo>"),
                SchoolGradeEntry(subject="Matemàtiques", grade_text="4.2", grade_numeric=4.2, term="1r Trimestre", comment_es="Repasar multiplicaciones"),
                SchoolGradeEntry(subject="Ciències", grade_text="AS", grade_numeric=6.5, term="1r Trimestre"),
            ],
            recorded_date="2026-12-20",
        )
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=False, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, MagicMock())
        u = MagicMock()
        u.effective_user.id = 111
        u.message.reply_text = AsyncMock()
        await assistant.cmd_notas(u, MagicMock())

        text = u.message.reply_text.call_args.args[0]
        assert u.message.reply_text.call_args.kwargs.get("parse_mode") == "HTML"
        assert "🌟" in text
        assert "⚠️" in text
        assert "✅" in text
        assert "&lt;ritmo&gt;" in text
        assert "1r Trimestre" in text
    finally:
        await db.close()


async def test_cmd_colegio_and_karim_french_school_alert(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.record_school_event(
            1,
            SchoolEventEntry(event_type="exam", title_es="Examen <Mate>", event_date="2027-01-15", summary_es="Tema 4"),
            source_uid="ev-1",
        )
        await db.record_school_event(
            2,
            SchoolEventEntry(event_type="absence", title_es="Ausencia mañana", event_date="2026-12-28", summary_es="Sin justificar"),
            source_uid="ev-2",
        )
        bot = MagicMock(send_message=AsyncMock())
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=False, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, MagicMock())
        assistant.bind_bot(bot)

        u = MagicMock()
        u.effective_user.id = 111
        u.message.reply_text = AsyncMock()
        await assistant.cmd_colegio(u, MagicMock())
        text = u.message.reply_text.call_args.args[0]
        assert "Examen &lt;Mate&gt;" in text
        assert "Ausencia mañana" in text

        # Karim receives discreet French school alert for failing grade + absence
        await assistant.send_karim_school_alert(
            title_es="Boletín y ausencia",
            summary_es="Falta hoy y 4 en Mate",
            failing_grades=[SchoolGradeEntry(subject="Matemàtiques", grade_text="4.0", grade_numeric=4.0, term="1r Trimestre")],
            absences=[SchoolEventEntry(event_type="absence", title_es="Ausencia escolar", event_date="2026-12-28", summary_es="Mañana")],
        )
        assert bot.send_message.await_count == 1
        assert bot.send_message.call_args.kwargs["chat_id"] == 222
        karim_text = bot.send_message.call_args.kwargs["text"]
        assert "Aythana" in karim_text
        assert "Matemàtiques" in karim_text
    finally:
        await db.close()
