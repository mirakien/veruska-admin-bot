from pathlib import Path

from veruska_bot.db import Database


async def test_expiring_documents_finance_rows_and_morning_brief(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        doc_id = await db.create_document(
            source="photo",
            category="00_Documentos_Importantes",
            title="TIE Veruska",
            sender_org="Policía Nacional",
            doc_date="2026-12-28",
            amount=None,
            currency=None,
            due_date=None,
            iban_or_ref=None,
            drive_file_id="drv-tie",
            drive_link=None,
            summary_es="Tarjeta TIE",
            searchable_text="TIE NIE tarjeta",
            expiry_date="2027-02-20",
        )
        expiring = await db.list_expiring_documents()
        assert len(expiring) == 1 and expiring[0]["id"] == doc_id
        assert await db.has_expiry_stage_sent(doc_id, "EXP-60") is False
        assert await db.mark_expiry_stage_sent(doc_id, "EXP-60") is True
        assert await db.mark_expiry_stage_sent(doc_id, "EXP-60") is False

        # Tasks for finance rows & morning brief
        await db.create_task(
            None, "Factura Pepper", "Pagar", "06_Facturas_y_Pagos", "high",
            120.0, "EUR", "2026-12-23", task_kind="action",
        )
        await db.create_task(
            None, "Cita CAP hoy", "Ir al CAP", "01_Salud_y_Seguros", "medium",
            None, None, "2026-12-28", task_kind="appointment",
        )
        await db.create_task(
            None, "Factura futura", "Mes que viene", "06_Facturas_y_Pagos", "low",
            50.0, "EUR", "2027-01-25", task_kind="action",
        )

        morning = await db.get_morning_brief_items("2026-12-28")
        assert len(morning) == 2
        assert {t["title_es"] for t in morning} == {"Factura Pepper", "Cita CAP hoy"}

        rows = await db.list_finance_rows()
        assert len(rows) == 2
        assert rows[0]["amount"] == 120.0
    finally:
        await db.close()
