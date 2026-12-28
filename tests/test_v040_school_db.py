from pathlib import Path

from veruska_bot.db import Database
from veruska_bot.models import SchoolEventEntry, SchoolGradeEntry, TriageResult, is_failing_grade


def test_catalan_and_numeric_failing_grade_detection():
    assert is_failing_grade("NA", None) is True
    assert is_failing_grade("No assolit", None) is True
    assert is_failing_grade("Insuficient", None) is True
    assert is_failing_grade("Suspenso", 3.5) is True
    assert is_failing_grade("4,5", 4.5) is True

    assert is_failing_grade("AS", None) is False
    assert is_failing_grade("Assolit", None) is False
    assert is_failing_grade("AN", None) is False
    assert is_failing_grade("AE (Excel·lent)", None) is False
    assert is_failing_grade("Notable", 8.0) is False
    assert is_failing_grade("5", 5.0) is False


def test_triage_result_school_fields_are_gemini_schema_safe():
    from google.genai._transformers import t_schema

    schema_dict = t_schema(None, TriageResult).model_dump(exclude_none=True)
    assert "school_grades" in schema_dict["properties"]
    assert "school_events" in schema_dict["properties"]
    assert "additional_properties" not in str(schema_dict).lower()


async def test_school_grades_upsert_and_events_dedup(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        g1 = SchoolGradeEntry(
            subject="Matemàtiques",
            grade_text="4.5",
            grade_numeric=4.5,
            term="1r Trimestre 2026-27",
            comment_es="Necesita practicar tablas.",
        )
        g2 = SchoolGradeEntry(
            subject="Català",
            grade_text="AE",
            grade_numeric=9.5,
            term="1r Trimestre 2026-27",
            comment_es="Muy buena expresión.",
        )
        assert g1.is_below_average is True
        assert g2.is_below_average is False

        await db.upsert_school_grades(1, [g1, g2], recorded_date="2026-12-20")
        assert len(await db.list_school_grades()) == 2

        # Re-uploading updated grade for same subject + term updates in place (no duplicate!)
        g1_updated = SchoolGradeEntry(
            subject="matemàtiques",
            grade_text="6.0",
            grade_numeric=6.0,
            term="1r Trimestre 2026-27",
            comment_es="¡Ha mejorado mucho!",
        )
        await db.upsert_school_grades(2, [g1_updated], recorded_date="2026-12-28")
        rows = await db.list_school_grades()
        assert len(rows) == 2
        math_row = next(r for r in rows if r["subject"].lower() == "matemàtiques")
        assert math_row["grade_numeric"] == 6.0
        assert math_row["is_below_average"] == 0

        # School events deduplicated by source_uid
        ev = SchoolEventEntry(
            event_type="exam",
            title_es="Examen de Matemáticas",
            event_date="2027-01-12",
            summary_es="Tema 4: fracciones",
        )
        id1 = await db.record_school_event(1, ev, source_uid="ical:uid-123")
        id2 = await db.record_school_event(1, ev, source_uid="ical:uid-123")
        assert id1 == id2

        upcoming = await db.list_upcoming_school_events("2026-12-28")
        assert len(upcoming) == 1
        assert upcoming[0]["title_es"] == "Examen de Matemáticas"
    finally:
        await db.close()
