from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from veruska_bot.barcelona_guide import lookup_barcelona_guide
from veruska_bot.db import Database
from veruska_bot.models import DRIVE_CATEGORIES, ReplyDraftResult, TriageResult
from veruska_bot.telegram_bot import TelegramAssistant


def test_aythana_school_category_supported_alongside_legacy_category():
    assert "07_Escuela_Aythana" in DRIVE_CATEGORIES
    assert "07_Colegio_y_Familia" in DRIVE_CATEGORIES

    t1 = TriageResult(
        classification="appointment",
        detected_language="ca",
        sender_org="Escola",
        category="07_Escuela_Aythana",
        urgency="medium",
        title_es="Reunión escolar de Aythana",
        summary_es="Reunión de padres el jueves.",
    )
    assert t1.category == "07_Escuela_Aythana"

    t2 = TriageResult(
        classification="info_archive_only",
        category="07_Colegio_y_Familia",
        title_es="Circular antigua",
        summary_es="Info",
    )
    assert t2.category == "07_Colegio_y_Familia"


def test_barcelona_guide_matches_catalan_school_and_edubcn():
    guide = lookup_barcelona_guide("Escola Pública", "Absència escolar d'Aythana i reunió AMPA / menjador")
    assert guide is not None
    assert "edubcn.cat" in guide.official_url


async def test_ad_hoc_school_draft_defaults_to_catalan(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        ai = MagicMock(
            compose_formal_reply=AsyncMock(
                return_value=ReplyDraftResult(
                    target_language="ca",
                    subject="Justificant d'absència d'Aythana",
                    body_formal="Benvolguts,\n\nL'Aythana no podrà assistir avui.\n\nAtentament,\nVeruska Borda",
                    summary_es="Avisas al colegio que Aythana no irá hoy.",
                )
            )
        )
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=False, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(search_sender_by_query=AsyncMock(return_value=None)), MagicMock(), ai, None, MagicMock())
        msg = MagicMock(reply_text=AsyncMock())
        await assistant._start_ad_hoc_draft(
            msg,
            recipient_query="colegio de Aythana",
            instruction="Aythana tiene fiebre hoy y no va a clase",
            voice_bytes=None,
        )
        # Third positional arg to compose_formal_reply is recipient_lang -> must be "ca"!
        assert ai.compose_formal_reply.call_args.args[2] == "ca"
    finally:
        await db.close()
