from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest

from veruska_bot.ai_engine import AIAnalysisError
from veruska_bot.calendar_sync import CalendarSync
from veruska_bot.db import Database
from veruska_bot.gmail_service import GmailService
from veruska_bot.google_auth import GoogleAuthManager, GoogleTransientError
from veruska_bot.models import CalendarEventData, EmailMessage, TriageResult
from veruska_bot.orchestrator import AdminOrchestrator
from veruska_bot.scheduler import SchedulerEngine
from veruska_bot.telegram_bot import TelegramAssistant

MAD = ZoneInfo("Europe/Madrid")


def test_finding_1_tzdata_declared_in_pyproject():
    pyproject = Path("veruska_admin_bot/pyproject.toml").read_text(encoding="utf-8")
    assert "tzdata" in pyproject
    assert Path("repository.yaml").exists()


async def test_finding_2_gemini_outage_caps_retries_and_reports_error(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        gmail = MagicMock()
        bad_msg = EmailMessage(
            message_id="bad-forever",
            thread_id="t1",
            source_box="inbox",
            sender="a@b.es",
            subject="Broken",
            body_text="text",
        )
        gmail.fetch_recent_messages = AsyncMock(side_effect=[[bad_msg], [], [bad_msg], [], [bad_msg], [], [bad_msg], []])
        ai = MagicMock(analyze_email=AsyncMock(side_effect=AIAnalysisError("403 quota")))
        orch = AdminOrchestrator(db=db, gmail=gmail, drive=MagicMock(), ai=ai, calendar=None, ha=None, notify_veruska=AsyncMock())

        now = datetime(2026, 12, 27, 12, 0, tzinfo=MAD)
        for _ in range(3):
            res = await orch.poll_gmail_once(now)
            assert res["errors"] == 1
            assert res["last_error"] is not None

        # 4th poll must skip dead-lettered email instead of calling Gemini forever
        res4 = await orch.poll_gmail_once(now)
        assert ai.analyze_email.await_count == 3
        assert res4["errors"] == 0
    finally:
        await db.close()


async def test_finding_3_gmail_skips_processed_ids_before_full_fetch_and_paginates():
    client = MagicMock()
    client.users.return_value.messages.return_value.list.return_value.execute.side_effect = [
        {"messages": [{"id": "already-done"}], "nextPageToken": "p2"},
        {"messages": [{"id": "new-2"}]},
    ]
    client.users.return_value.messages.return_value.get.return_value.execute.return_value = {
        "id": "new-2",
        "threadId": "t2",
        "labelIds": ["INBOX"],
        "snippet": "Hola",
        "payload": {
            "headers": [
                {"name": "From", "value": "CAP <cap@catsalut.cat>"},
                {"name": "Subject", "value": "Cita"},
                {"name": "Message-ID", "value": "<rfc-123@catsalut.cat>"},
            ],
            "body": {"data": "SG9sYQ=="},
        },
    }
    svc = GmailService(client)
    msgs = await svc.fetch_recent_messages("inbox", lookback_days=7, skip_ids={"already-done"})
    assert [m.message_id for m in msgs] == ["new-2"]
    assert msgs[0].rfc_message_id == "<rfc-123@catsalut.cat>"
    assert client.users.return_value.messages.return_value.get.call_count == 1
    first_query = client.users.return_value.messages.return_value.list.call_args_list[0].kwargs["q"]
    assert "-label:AdminBot/Archivado" in first_query


def test_finding_4_run_sh_updates_newer_token_and_transient_error_separated(tmp_path: Path, monkeypatch):
    from veruska_bot.main import sync_google_token_option

    run_sh = Path("veruska_admin_bot/run.sh").read_text(encoding="utf-8")
    assert "-nt" in run_sh

    tok_path = tmp_path / "google_token.json"
    assert sync_google_token_option(tok_path, '{"token":"a","refresh_token":"rt1"}') is True
    # Same refresh_token must NOT clobber fresher access token on disk
    tok_path.write_text('{"token":"fresh","refresh_token":"rt1"}', encoding="utf-8")
    assert sync_google_token_option(tok_path, '{"token":"old","refresh_token":"rt1"}') is False
    assert '"fresh"' in tok_path.read_text(encoding="utf-8")
    # New refresh_token MUST overwrite stale token
    assert sync_google_token_option(tok_path, '{"token":"b","refresh_token":"rt2"}') is True
    assert '"rt2"' in tok_path.read_text(encoding="utf-8")

    token_file = tmp_path / "google_token2.json"
    token_file.write_text("{}")
    fake_creds = MagicMock(valid=False, expired=True, refresh_token="rt")
    fake_creds.refresh.side_effect = TimeoutError("network blip")
    monkeypatch.setattr(
        "veruska_bot.google_auth.Credentials.from_authorized_user_file",
        lambda *a, **kw: fake_creds,
    )
    mgr = GoogleAuthManager(token_file)
    with pytest.raises(GoogleTransientError):
        mgr.get_credentials()


async def test_finding_5_stale_karim_and_reply_callbacks_do_not_reopen_closed_task(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        tid = await db.create_task(None, "Factura", "Pagar", "06_Facturas_y_Pagos", "high", 50.0, "EUR", "2026-12-29")
        await db.update_task_status(tid, "done")

        bot = MagicMock(send_message=AsyncMock())
        ctx = MagicMock(bot=bot)
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, MagicMock())

        for uid, data in [(111, f"karim:{tid}"), (111, f"reply:{tid}"), (222, f"k_take:{tid}"), (222, f"k_remind:{tid}")]:
            cb = MagicMock()
            cb.effective_user.id = uid
            cb.callback_query.data = data
            cb.callback_query.answer = AsyncMock()
            cb.callback_query.edit_message_reply_markup = AsyncMock()
            await assistant.handle_callback(cb, ctx)

        task = await db.get_task(tid)
        assert task["status"] == "done"
        assert bot.send_message.await_count == 0
    finally:
        await db.close()


async def test_finding_6_failed_telegram_send_does_not_suppress_escalation_retry(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        tid = await db.create_task(
            None,
            "Cuenta bloqueada",
            "Urgente",
            "04_Banco_y_Finanzas",
            "critical",
            None,
            None,
            None,
            created_at="2026-12-25T10:00:00+01:00",
        )
        n_kar = AsyncMock(side_effect=[RuntimeError("Telegram 502"), None])
        sched = SchedulerEngine(db, None, AsyncMock(), n_kar, AsyncMock(), AsyncMock())

        # First tick fails delivery -> must NOT mark escalated
        await sched.run_reminder_and_escalation_tick(datetime(2026, 12, 27, 11, 0, tzinfo=MAD))
        assert (await db.get_task(tid))["escalated_to_karim_at"] is None

        # Second tick succeeds -> now marked escalated
        await sched.run_reminder_and_escalation_tick(datetime(2026, 12, 27, 11, 10, tzinfo=MAD))
        assert (await db.get_task(tid))["escalated_to_karim_at"] is not None
    finally:
        await db.close()


async def test_finding_7_nighttime_medium_email_delivers_deferred_alert_at_morning(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        gmail = MagicMock()
        gmail.fetch_recent_messages = AsyncMock(
            side_effect=[
                [EmailMessage(message_id="night-1", thread_id="t1", source_box="inbox", sender="escola@bcn.cat", subject="Excursió", body_text="Firmar")],
                [],
            ]
        )
        gmail.apply_label = AsyncMock()
        ai = MagicMock(
            analyze_email=AsyncMock(
                return_value=TriageResult(
                    classification="action_needed",
                    detected_language="ca",
                    sender_org="Escola",
                    category="07_Colegio_y_Familia",
                    urgency="medium",
                    title_es="Autorización excursión",
                    summary_es="Firmar papel.",
                    action_es="Firmar",
                    due_date="2027-01-20",
                )
            )
        )
        drive = MagicMock(upload_bytes=AsyncMock(return_value=("drv-n1", "https://drive/n1")))
        notify_new = AsyncMock()
        orch = AdminOrchestrator(db=db, gmail=gmail, drive=drive, ai=ai, calendar=None, ha=None, notify_veruska=notify_new)

        # Arrives at 23:00 -> quiet hours, deferred
        await orch.poll_gmail_once(datetime(2026, 12, 27, 23, 0, tzinfo=MAD))
        assert notify_new.await_count == 0
        tasks = await db.list_active_tasks()
        assert tasks[0]["needs_initial_alert"] == 1

        # Next morning 09:05 -> scheduler delivers deferred initial alert
        notify_rem = AsyncMock()
        sched = SchedulerEngine(db, None, notify_rem, AsyncMock(), AsyncMock(), AsyncMock())
        await sched.run_reminder_and_escalation_tick(datetime(2026, 12, 28, 9, 5, tzinfo=MAD))
        assert notify_rem.await_count == 1
        assert notify_rem.call_args.kwargs["stage"] == "INITIAL_ALERT"
        assert (await db.get_task(tasks[0]["id"]))["needs_initial_alert"] == 0
    finally:
        await db.close()


async def test_finding_8_all_day_calendar_event_sets_exclusive_next_day_end(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        client = MagicMock()
        client.events.return_value.insert.return_value.execute.return_value = {"id": "evt-allday"}
        sync = CalendarSync(client, db)
        ev = CalendarEventData(title="Festa escola", start_iso="2027-01-20", end_iso=None)
        await sync.create_event_if_new("email:allday", ev)
        body = client.events.return_value.insert.call_args.kwargs["body"]
        assert body["start"] == {"date": "2027-01-20"}
        assert body["end"] == {"date": "2027-01-21"}
    finally:
        await db.close()


async def test_finding_9_fts5_stopwords_do_not_leak_unrelated_documents(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.create_document(
            source="email",
            category="01_Salud_y_Seguros",
            title="Informe del médico",
            sender_org="CatSalut",
            doc_date="2026-12-20",
            amount=None,
            currency=None,
            due_date=None,
            iban_or_ref=None,
            drive_file_id="drv-med",
            drive_link=None,
            summary_es="Resultado del análisis",
            searchable_text="resultado del analisis medico catsalut",
        )
        # Searching for an unrelated document sharing only stopword "del" must return empty
        assert await db.search_documents("contrato del coche") == []
    finally:
        await db.close()


async def test_finding_10_explain_catches_ai_error_and_persists_detected_language(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        doc_id = await db.create_document(
            "email",
            "07_Colegio_y_Familia",
            "Circular",
            "Colegio San Juan",
            "2026-12-27",
            None,
            None,
            None,
            None,
            "drv-1",
            None,
            "Circular",
            "Circular colegio",
            detected_language="es",
        )
        doc = await db.get_document(doc_id)
        assert doc["detected_language"] == "es"

        tid = await db.create_task(doc_id, "Circular", "Leer", "07_Colegio_y_Familia", "low", None, None, None)
        ai = MagicMock(explain_more=AsyncMock(side_effect=AIAnalysisError("down")))
        bot = MagicMock(send_message=AsyncMock())
        settings = MagicMock(
            veruska_telegram_id=111,
            karim_telegram_id=222,
            timezone="Europe/Madrid",
            is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), ai, None, MagicMock())
        cb = MagicMock()
        cb.effective_user.id = 111
        cb.callback_query.data = f"explain:{tid}"
        cb.callback_query.answer = AsyncMock()
        await assistant.handle_callback(cb, MagicMock(bot=bot))
        assert bot.send_message.await_count == 1
    finally:
        await db.close()


async def test_finding_11_weekly_stats_normalizes_madrid_since_iso_to_utc(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.create_document(
            "email", "06_Facturas_y_Pagos", "Doc", "Org", "2026-12-27",
            None, None, None, None, "d1", None, "Sum", "text",
        )
        # Force created_at to 18:30 UTC (= 19:30 Europe/Madrid)
        await db.conn.execute("UPDATE documents SET created_at = '2026-12-27T18:30:00+00:00'")
        await db.conn.commit()
        # Query since 19:00 Europe/Madrid (= 18:00 UTC) -> MUST include the 18:30 UTC doc!
        stats = await db.get_weekly_stats("2026-12-27T19:00:00+01:00")
        assert stats["archived_count"] == 1
    finally:
        await db.close()


async def test_model_change_resets_email_failures_and_defaults_to_gemini_helium(tmp_path: Path):
    from veruska_bot.config import Settings
    from veruska_bot.main import reset_failures_if_model_changed

    s = Settings(
        telegram_bot_token="t",
        veruska_telegram_id=1,
        karim_telegram_id=2,
        gemini_api_key="k",
    )
    assert s.gemini_model == "gemini-helium"

    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        for _ in range(3):
            await db.record_email_failure("m-404", "404 model deprecated")
        assert "m-404" in await db.list_known_email_ids(max_failures=3)
        assert await reset_failures_if_model_changed(db, "gemini-2.5-flash") is True
        assert await reset_failures_if_model_changed(db, "gemini-2.5-flash") is False
        for _ in range(3):
            await db.record_email_failure("m-404", "404 model deprecated")
        assert await reset_failures_if_model_changed(db, "gemini-helium") is True
        assert "m-404" not in await db.list_known_email_ids(max_failures=3)
    finally:
        await db.close()
