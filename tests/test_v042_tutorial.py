from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from veruska_bot.db import Database
from veruska_bot.telegram_bot import TelegramAssistant, build_tutorial_keyboard


async def test_cmd_tutorial_shows_compact_menu_and_interactive_pages(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        ai = MagicMock(synthesize_speech_es=AsyncMock(return_value=b"RIFFWAVE"))
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            enable_voice_replies=True,
            is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), ai, None, MagicMock())

        # /tutorial welcome card is short, visual, and has interactive section + audio buttons
        u = MagicMock()
        u.effective_user.id = 111
        u.message.reply_text = AsyncMock()
        await assistant.cmd_tutorial(u, MagicMock())

        welcome_text = u.message.reply_text.call_args.args[0]
        assert len(welcome_text) <= 800
        assert u.message.reply_text.call_args.kwargs.get("parse_mode") == "HTML"
        kb = u.message.reply_text.call_args.kwargs["reply_markup"]
        cb_data = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        assert "tut:pagos" in cb_data
        assert "tut:colegio" in cb_data
        assert "tut:fotos" in cb_data
        assert "tut:correos" in cb_data
        assert "tut:audio" in cb_data

        # Clicking each tutorial chapter edits the message cleanly
        for section, expected_word in (
            ("pagos", "/pendientes"),
            ("colegio", "/notas"),
            ("fotos", "/buscar"),
            ("correos", "/perfil"),
        ):
            cb = MagicMock()
            cb.effective_user.id = 111
            cb.callback_query.data = f"tut:{section}"
            cb.callback_query.answer = AsyncMock()
            cb.callback_query.edit_message_text = AsyncMock()
            await assistant.handle_callback(cb, MagicMock(bot=MagicMock()))
            edited = cb.callback_query.edit_message_text.call_args.args[0]
            assert expected_word in edited
            assert cb.callback_query.edit_message_text.call_args.kwargs.get("parse_mode") == "HTML"

        # Clicking tut:audio sends Spanish TTS walkthrough
        bot = MagicMock(send_audio=AsyncMock(), send_message=AsyncMock())
        cb_aud = MagicMock()
        cb_aud.effective_user.id = 111
        cb_aud.callback_query.data = "tut:audio"
        cb_aud.callback_query.answer = AsyncMock()
        await assistant.handle_callback(cb_aud, MagicMock(bot=bot))
        assert ai.synthesize_speech_es.await_count == 1
        assert bot.send_audio.await_count == 1
    finally:
        await db.close()


async def test_register_bot_commands_sets_telegram_menu():
    kb = build_tutorial_keyboard()
    assert len(kb.inline_keyboard) >= 3

    bot = MagicMock(set_my_commands=AsyncMock())
    await TelegramAssistant.register_bot_commands(bot)
    assert bot.set_my_commands.await_count == 1
    cmds = bot.set_my_commands.call_args.args[0]
    names = [c.command for c in cmds]
    assert "tutorial" in names
    assert "pendientes" in names
    assert "notas" in names
    assert "colegio" in names
    assert "gastos" in names
    assert "perfil" in names
