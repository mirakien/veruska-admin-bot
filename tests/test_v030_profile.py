from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.ai_engine import filter_profile_for_email
from veruska_bot.db import Database
from veruska_bot.models import PROFILE_FIELDS, TriageResult
from veruska_bot.orchestrator import AdminOrchestrator
from veruska_bot.telegram_bot import TelegramAssistant

MAD = ZoneInfo("Europe/Madrid")


async def test_profile_db_non_destructive_upsert_and_delete(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        assert "nie" in PROFILE_FIELDS
        assert await db.set_profile_field("nie", "Y1234567X", overwrite=True) is True
        # Auto-extraction (overwrite=False) MUST NOT overwrite manually verified NIE
        assert await db.set_profile_field("nie", "Y9999999Z", overwrite=False) is False
        # Auto-extraction fills blank fields cleanly
        assert await db.set_profile_field("catsalut_tsi", "BORD1900010100", overwrite=False) is True

        prof = await db.get_profile()
        assert prof["nie"] == "Y1234567X"
        assert prof["catsalut_tsi"] == "BORD1900010100"

        assert await db.delete_profile_field("catsalut_tsi") is True
        assert "catsalut_tsi" not in await db.get_profile()
    finally:
        await db.close()


def test_filter_profile_for_email_never_leaks_bank_iban_to_unrelated_emails():
    profile = {
        "full_name": "Veruska Borda",
        "nie": "Y1234567X",
        "phone": "+34 600 111 222",
        "bank_iban": "ES9121000418450200051332",
        "child_name": "Aythana",
    }
    school_filtered = filter_profile_for_email(profile, "Escola pública absència escolar Aythana")
    assert "bank_iban" not in school_filtered
    assert school_filtered["child_name"] == "Aythana"

    bank_filtered = filter_profile_for_email(profile, "CaixaBank devolución pago domiciliación IBAN")
    assert bank_filtered["bank_iban"] == "ES9121000418450200051332"


async def test_cmd_perfil_and_paper_auto_extract(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            enable_voice_replies=False,
            is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, MagicMock())

        # Set NIE via /perfil nie Y1234567X
        u_set = MagicMock()
        u_set.effective_user.id = 111
        u_set.message.reply_text = AsyncMock()
        await assistant.cmd_perfil(u_set, MagicMock(args=["nie", "Y1234567X"]))
        assert (await db.get_profile())["nie"] == "Y1234567X"

        # View via /perfil -> copyable <code>
        u_view = MagicMock()
        u_view.effective_user.id = 111
        u_view.message.reply_text = AsyncMock()
        await assistant.cmd_perfil(u_view, MagicMock(args=[]))
        assert "<code>Y1234567X</code>" in u_view.message.reply_text.call_args.args[0]

        # Orchestrator paper upload auto-extracts address without overwriting NIE
        ai = MagicMock(
            analyze_paper_document=AsyncMock(
                return_value=TriageResult(
                    classification="info_archive_only",
                    detected_language="es",
                    sender_org="Ajuntament",
                    category="00_Documentos_Importantes",
                    urgency="low",
                    title_es="Volante padrón",
                    summary_es="Padrón",
                    extracted_profile={"nie": "WRONG999", "address": "Carrer Major 10, Barcelona"},
                )
            )
        )
        drive = MagicMock(upload_bytes=AsyncMock(return_value=("d-padron", "https://d")))
        orch = AdminOrchestrator(db=db, gmail=MagicMock(), drive=drive, ai=ai, calendar=None, ha=None, notify_veruska=AsyncMock())
        await orch.process_paper_document(b"img", "image/jpeg", "padron.jpg", "", datetime(2026, 12, 28, 11, 0, tzinfo=MAD))
        prof = await db.get_profile()
        assert prof["nie"] == "Y1234567X"
        assert prof["address"] == "Carrer Major 10, Barcelona"

        # Delete via /perfil borrar address
        u_del = MagicMock()
        u_del.effective_user.id = 111
        u_del.message.reply_text = AsyncMock()
        await assistant.cmd_perfil(u_del, MagicMock(args=["borrar", "address"]))
        assert "address" not in await db.get_profile()
    finally:
        await db.close()
