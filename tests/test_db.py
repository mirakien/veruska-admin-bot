from pathlib import Path

from veruska_bot.db import Database


async def test_email_deduplication_and_reminder_idempotency(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        assert (
            await db.record_processed_email(
                "msg-1", "thr-1", "inbox", "a@b.es", "IBI", "action_needed", "high", "Resumen", None
            )
            is True
        )
        assert await db.is_email_processed("msg-1") is True
        assert (
            await db.record_processed_email(
                "msg-1", "thr-1", "inbox", "a@b.es", "IBI", "action_needed", "high", "Resumen", None
            )
            is False
        )
        task_id = await db.create_task(
            None,
            "Pagar IBI",
            "Detalle",
            "03_Ayuntamiento_y_Generalitat",
            "high",
            210.0,
            "EUR",
            "2027-01-10",
        )
        assert await db.mark_reminder_stage_sent(task_id, "D-3") is True
        assert await db.mark_reminder_stage_sent(task_id, "D-3") is False
    finally:
        await db.close()


async def test_fts5_document_search_and_rolling_history(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        doc_id = await db.create_document(
            source="email",
            category="01_Salud_y_Seguros",
            title="Póliza Adeslas 2026",
            sender_org="Adeslas",
            doc_date="2026-12-20",
            amount=85.0,
            currency="EUR",
            due_date=None,
            iban_or_ref=None,
            drive_file_id="drv-123",
            drive_link="https://drive/123",
            summary_es="Seguro médico anual",
            searchable_text="Adeslas seguro salud poliza dental",
            contact_email="clientes@adeslas.es",
        )
        hits = await db.search_documents("seguro adeslas?")
        assert len(hits) == 1 and hits[0]["id"] == doc_id
        assert await db.find_known_sender_email("Adeslas") == "clientes@adeslas.es"

        for i in range(15):
            await db.append_conversation(111, "user", f"msg-{i}", max_history=12)
        hist = await db.get_conversation(111, limit=12)
        assert len(hist) == 12
        assert hist[0]["content"] == "msg-3"
    finally:
        await db.close()


async def test_draft_replies_state_and_weekly_stats(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        did = await db.create_draft_reply(
            gmail_thread_id="thr-1",
            gmail_message_id="msg-1",
            to_email="atc@gencat.cat",
            subject="Re: IBI",
            target_language="ca",
            body_formal="Benvolguts...",
            summary_es="Pides un aplazamiento.",
        )
        draft = await db.get_draft_reply(did)
        assert draft is not None and draft["status"] == "pending_confirm"
        await db.update_draft_body(did, "Benvolguts v2", "Versión corregida")
        await db.update_draft_status(did, "sent")
        draft2 = await db.get_draft_reply(did)
        assert draft2["body_formal"] == "Benvolguts v2" and draft2["status"] == "sent"

        await db.set_state("last_poll", "2026-12-27T20:00:00+01:00")
        assert await db.get_state("last_poll") == "2026-12-27T20:00:00+01:00"

        await db.create_document(
            source="email",
            category="06_Facturas_y_Pagos",
            title="Recibo",
            sender_org="Endesa",
            doc_date="2026-12-27",
            amount=50.0,
            currency="EUR",
            due_date=None,
            iban_or_ref=None,
            drive_file_id="d1",
            drive_link=None,
            summary_es="Luz",
            searchable_text="Endesa luz",
        )
        stats = await db.get_weekly_stats("2026-01-01T00:00:00+00:00")
        assert stats["archived_count"] == 1
    finally:
        await db.close()
