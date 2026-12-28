from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.ai_engine import filter_profile_for_email
from veruska_bot.barcelona_guide import lookup_barcelona_guide
from veruska_bot.db import Database
from veruska_bot.gmail_service import GmailService
from veruska_bot.models import EmailMessage, ExtractedProfile, ReplyDraftResult, TriageResult
from veruska_bot.orchestrator import AdminOrchestrator
from veruska_bot.scheduler import SchedulerEngine
from veruska_bot.telegram_bot import TelegramAssistant

MAD = ZoneInfo("Europe/Madrid")


async def test_fix_1_alexa_d0_reminder_never_speaks_raw_title_or_amounts(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.create_task(
            None,
            "Pagar multa 250.00 EUR IBAN ES9121000418450200051332 NIE Y1234567X",
            "Urgente",
            "02_Hacienda_e_Impuestos",
            "critical",
            250.0,
            "EUR",
            "2026-12-28",
        )
        ha = MagicMock(
            sync_completions_from_ha=AsyncMock(return_value=[]),
            send_alexa_alert=AsyncMock(return_value=True),
        )
        sched = SchedulerEngine(db, ha, AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock())
        await sched.run_reminder_and_escalation_tick(datetime(2026, 12, 28, 11, 0, tzinfo=MAD))
        assert ha.send_alexa_alert.await_count == 1
        spoken = ha.send_alexa_alert.call_args.args[0]
        assert "250" not in spoken
        assert "ES91" not in spoken
        assert "Y1234567X" not in spoken
        assert "Telegram" in spoken
    finally:
        await db.close()


async def test_fix_2_estafa_and_bank_instruction_never_route_to_school_email(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.set_profile_field("school_email", "secretaria@escola.cat", overwrite=True)
        ai = MagicMock(
            compose_formal_reply=AsyncMock(
                return_value=ReplyDraftResult(
                    target_language="es",
                    subject="Reclamación",
                    body_formal="Buenos días,\n\nReclamo un cargo.\n\nUn cordial saludo,\nVeruska Borda",
                    summary_es="Reclamas al banco.",
                )
            )
        )
        gmail = MagicMock(search_sender_by_query=AsyncMock(return_value=None))
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=False, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, gmail, MagicMock(), ai, None, MagicMock())
        msg = MagicMock(reply_text=AsyncMock())

        # "estafa" contains substring "afa" -> MUST NOT route to school_email or Catalan!
        await assistant._start_ad_hoc_draft(
            msg,
            recipient_query="mi banco",
            instruction="Quiero reclamar una estafa con la tarjeta",
            voice_bytes=None,
        )
        assert ai.compose_formal_reply.call_args.args[2] == "es"
        d1 = await db.get_draft_reply(1)
        assert d1 is not None and d1["to_email"] is None

        # Bank recipient mentioning school in instruction -> stays Spanish, NOT school_email
        await assistant._start_ad_hoc_draft(
            msg,
            recipient_query="CaixaBank",
            instruction="Devuélveme el recibo del colegio de Aythana",
            voice_bytes=None,
        )
        assert ai.compose_formal_reply.call_args.args[2] == "es"
        d2 = await db.get_draft_reply(2)
        assert d2 is not None and d2["to_email"] is None
    finally:
        await db.close()


async def test_fix_3_and_4_typed_extracted_profile_blocks_iban_and_trash_and_strict_filter(tmp_path: Path):
    # Typed ExtractedProfile never accepts bank_iban or full_name
    t = TriageResult(
        classification="info_archive_only",
        title_es="Recibo",
        summary_es="Ok",
        extracted_profile={"nie": "Y1111111A", "bank_iban": "ES99999999", "full_name": "Scammer"},
    )
    assert isinstance(t.extracted_profile, ExtractedProfile)
    assert t.extracted_profile.nie == "Y1111111A"
    assert not hasattr(t.extracted_profile, "bank_iban")

    # Strict filter_profile_for_email does not trigger on "ten en cuenta", "watch", or school "pago"
    prof = {"nie": "Y1111111A", "bank_iban": "ES9121000418450200051332"}
    assert "bank_iban" not in filter_profile_for_email(prof, "Ten en cuenta que hoy hay watch party")
    assert "bank_iban" not in filter_profile_for_email(prof, "Pago excursión colegio Aythana")
    assert "bank_iban" in filter_profile_for_email(prof, "CaixaBank devolución domiciliación")

    # Trash-rescued emails must NOT auto-populate user_profile
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        gmail = MagicMock(
            fetch_recent_messages=AsyncMock(
                side_effect=[
                    [],
                    [EmailMessage(message_id="m-trash", thread_id="t1", source_box="trash", sender="x@y.com", subject="NIE", body_text="...")],
                ]
            ),
            recover_from_trash_to_archive=AsyncMock(),
        )
        ai = MagicMock(
            analyze_email=AsyncMock(
                return_value=TriageResult(
                    classification="info_archive_only", title_es="Doc", summary_es="Doc",
                    extracted_profile={"nie": "Y8888888Z"},
                )
            )
        )
        drive = MagicMock(upload_bytes=AsyncMock(return_value=("d1", "https://d")))
        orch = AdminOrchestrator(db=db, gmail=gmail, drive=drive, ai=ai, calendar=None, ha=None, notify_veruska=AsyncMock())
        await orch.poll_gmail_once(datetime(2026, 12, 28, 12, 0, tzinfo=MAD))
        assert "nie" not in await db.get_profile()
    finally:
        await db.close()


async def test_fix_5_and_8_attachment_failure_aborts_send_and_overflow_warns(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        d1 = await db.create_document("photo", "00_Documentos_Importantes", "Doc 1", "Org", "2026-12-28", None, None, None, None, "f1", None, "s", "doc1 alpha")
        await db.create_document("photo", "00_Documentos_Importantes", "Doc 2", "Org", "2026-12-28", None, None, None, None, "f2", None, "s", "doc2 beta")
        await db.create_document("photo", "00_Documentos_Importantes", "Doc 3", "Org", "2026-12-28", None, None, None, None, "f3", None, "s", "doc3 gamma")
        await db.create_document("photo", "00_Documentos_Importantes", "Doc 4", "Org", "2026-12-28", None, None, None, None, "f4", None, "s", "doc4 delta")

        drive = MagicMock(download_bytes=AsyncMock(side_effect=RuntimeError("Drive 500")))
        gmail = MagicMock(send_email_detailed=AsyncMock(return_value=("m1", "t1")))
        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=False, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, gmail, drive, MagicMock(), None, MagicMock())

        ids, _titles, missing = await assistant._resolve_attachment_queries(["alpha", "beta", "gamma", "delta"])
        assert len(ids) == 3
        assert any("delta" in m for m in missing)

        did = await db.create_draft_reply(None, None, "a@b.es", "Test", "es", "Body", "Sum", attachment_doc_ids=[d1])
        cb = MagicMock()
        cb.effective_user.id = 111
        cb.callback_query.data = f"send:{did}"
        cb.callback_query.answer = AsyncMock()
        cb.callback_query.edit_message_text = AsyncMock()
        bot = MagicMock(send_message=AsyncMock())
        await assistant.handle_callback(cb, MagicMock(bot=bot))

        # Download failure MUST abort send so we never send "Adjunto mi NIE" with 0 attachments!
        assert gmail.send_email_detailed.await_count == 0
        assert (await db.get_draft_reply(did))["status"] == "pending_confirm"
        assert bot.send_message.await_count == 1
    finally:
        await db.close()


async def test_fix_7_has_external_reply_returns_false_when_sent_id_not_found():
    client = MagicMock()
    client.users.return_value.threads.return_value.get.return_value.execute.return_value = {
        "messages": [
            {"id": "orig-incoming-1", "labelIds": ["INBOX"]},
        ]
    }
    svc = GmailService(client)
    assert await svc.has_external_reply("thr-1", "missing-sent-id") is False


async def test_fix_9_10_12_single_trial_task_real_email_date_and_oldest_first_hike(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        # Polled newest-first: Dec 20 (84 EUR) then Nov 20 (60 EUR) + free trial
        gmail = MagicMock()
        gmail.fetch_recent_messages = AsyncMock(
            side_effect=[
                [
                    EmailMessage(
                        message_id="m-dec", thread_id="t1", source_box="inbox",
                        sender="a@endesa.es", subject="Factura dic", body_text="84 EUR",
                        received_at="Sun, 20 Dec 2026 10:00:00 +0100",
                    ),
                    EmailMessage(
                        message_id="m-nov", thread_id="t2", source_box="inbox",
                        sender="a@endesa.es", subject="Factura nov", body_text="60 EUR",
                        received_at="Fri, 20 Nov 2026 10:00:00 +0100",
                    ),
                    EmailMessage(
                        message_id="m-trial", thread_id="t3", source_box="inbox",
                        sender="a@google.com", subject="Trial", body_text="9.99 EUR",
                        received_at="Mon, 28 Dec 2026 09:00:00 +0100",
                    ),
                ],
                [],
            ]
        )
        gmail.apply_label = AsyncMock()
        # Because orchestrator processes oldest-first (reversed), analyze_email receives: m-trial, m-nov, m-dec
        async def _analyze(msg):
            if msg.message_id == "m-nov":
                return TriageResult(
                    classification="action_needed", sender_org="Endesa",
                    category="05_Vivienda_y_Suministros", urgency="medium",
                    title_es="Luz nov", summary_es="60 EUR", amount=60.0, currency="EUR",
                )
            if msg.message_id == "m-dec":
                return TriageResult(
                    classification="action_needed", sender_org="Endesa",
                    category="05_Vivienda_y_Suministros", urgency="medium",
                    title_es="Luz dic", summary_es="84 EUR", amount=84.0, currency="EUR",
                )
            return TriageResult(
                classification="info_archive_only", sender_org="Google One",
                category="09_Suscripciones_y_Compras", urgency="medium",
                title_es="Trial Google One", summary_es="9.99 EUR", amount=9.99, currency="EUR",
                due_date="2027-01-10", is_subscription_renewal=True, is_free_trial=True,
            )

        ai = MagicMock(analyze_email=AsyncMock(side_effect=_analyze))
        drive = MagicMock(
            upload_bytes=AsyncMock(return_value=("d1", "https://d")),
            sync_finance_sheet=AsyncMock(return_value=("s1", "https://s")),
        )
        notify = AsyncMock()
        orch = AdminOrchestrator(db=db, gmail=gmail, drive=drive, ai=ai, calendar=None, ha=None, notify_veruska=notify)
        await orch.poll_gmail_once(datetime(2026, 12, 28, 12, 0, tzinfo=MAD))

        # Only ONE task for Google One free trial (no duplicate!)
        tasks = await db.list_active_tasks()
        g_tasks = [t for t in tasks if "Google One" in t["title_es"]]
        assert len(g_tasks) == 1
        assert g_tasks[0]["task_kind"] == "trial_cancel"

        # Nov bill recorded in 2026-11, Dec bill in 2026-12 (NOT both in Dec!)
        nov_spend = await db.get_monthly_spending("2026-11")
        dec_spend = await db.get_monthly_spending("2026-12")
        assert nov_spend["total_eur"] == 60.0
        assert dec_spend["total_eur"] == 93.99  # 84.00 + 9.99

        # Hike (+40%) detected on Dec bill because oldest-first ran Nov before Dec!
        hikes = [c.kwargs.get("price_hike_pct") for c in notify.call_args_list]
        assert 40 in hikes
    finally:
        await db.close()


def test_fix_13_barcelona_guide_catalan_cap_word_and_generalitat_school_priority():
    # Lowercase Catalan "cap" ("no/any") in a school email MUST match school (edubcn.cat), NOT CatSalut!
    g1 = lookup_barcelona_guide("Direcció", "No hi ha cap alumne afectat a l'escola d'Aythana")
    assert g1 is not None and "edubcn.cat" in g1.official_url

    # Uppercase "CAP" still matches CatSalut
    g2 = lookup_barcelona_guide("Salut", "Cita en el CAP Manso")
    assert g2 is not None and "lamevasalut.gencat.cat" in g2.official_url

    # Generic "Generalitat de Catalunya" sender with school content matches specific school guide
    g3 = lookup_barcelona_guide("Generalitat de Catalunya", "Reunió AMPA i menjador escolar")
    assert g3 is not None and "edubcn.cat" in g3.official_url
