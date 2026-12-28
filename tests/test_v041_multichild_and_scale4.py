from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from veruska_bot.db import Database
from veruska_bot.models import SchoolGradeEntry, is_failing_grade
from veruska_bot.telegram_bot import TelegramAssistant


def test_catalan_eso_scale_1_to_4_and_primary_qualitative_grades():
    # ESO 1-4 scale: ONLY 1 is failing; 2 is passing; 3 & 4 are notable/excellent!
    assert is_failing_grade("1", 1.0, scale_max=4) is True
    assert is_failing_grade("2", 2.0, scale_max=4) is False
    assert is_failing_grade("3", 3.0, scale_max=4) is False
    assert is_failing_grade("4", 4.0, scale_max=4) is False

    g_ok = SchoolGradeEntry(student_name="Estudiante A", subject="Matemàtiques", grade_text="2", grade_numeric=2.0, scale_max=4, absenteeism_pct=15.0)
    g_fail = SchoolGradeEntry(student_name="Estudiante A", subject="Educació Física", grade_text="1", grade_numeric=1.0, scale_max=4)
    g_star = SchoolGradeEntry(student_name="Estudiante A", subject="Religió", grade_text="4", grade_numeric=4.0, scale_max=4)
    assert g_ok.is_below_average is False
    assert g_fail.is_below_average is True
    assert g_star.is_below_average is False

    # Badges for 1-4 scale
    assert TelegramAssistant._grade_badge({"grade_text": "1", "grade_numeric": 1.0, "scale_max": 4, "is_below_average": 1}) == "⚠️"
    assert TelegramAssistant._grade_badge({"grade_text": "2", "grade_numeric": 2.0, "scale_max": 4, "is_below_average": 0}) == "✅"
    assert TelegramAssistant._grade_badge({"grade_text": "3", "grade_numeric": 3.0, "scale_max": 4, "is_below_average": 0}) == "🌟"
    assert TelegramAssistant._grade_badge({"grade_text": "4", "grade_numeric": 4.0, "scale_max": 4, "is_below_average": 0}) == "🌟"


async def test_multichild_same_subject_does_not_collide_and_renders_grouped(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        grades = [
            SchoolGradeEntry(
                student_name="Alumna 1",
                subject="Matemàtiques",
                grade_text="2",
                grade_numeric=2.0,
                scale_max=4,
                absenteeism_pct=15.0,
                term="1a Av.",
            ),
            SchoolGradeEntry(
                student_name="Alumna 2",
                subject="Matemàtiques",
                grade_text="No assoliment",
                term="1a Av.",
            ),
        ]
        saved, newly_failing = await db.upsert_school_grades(1, grades, recorded_date="2026-12-28")
        assert saved == 2
        assert len(newly_failing) == 1
        assert newly_failing[0].student_name == "Alumna 2"

        rows = await db.list_school_grades()
        assert len(rows) == 2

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
        assert "Alumna 1" in text
        assert "Alumna 2" in text
        assert "15%" in text
    finally:
        await db.close()
