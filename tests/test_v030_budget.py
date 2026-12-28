from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.db import Database
from veruska_bot.ha_bridge import HomeAssistantBridge
from veruska_bot.models import EmailMessage, TriageResult
from veruska_bot.orchestrator import AdminOrchestrator, compute_price_hike_pct
from veruska_bot.telegram_bot import TelegramAssistant

MAD = ZoneInfo("Europe/Madrid")


def test_compute_price_hike_pct_respects_20pct_and_5eur_floors():
    assert compute_price_hike_pct(50.0, 65.0) == 30
    assert compute_price_hike_pct(50.0, 55.0) is None  # +10% < 20%
    assert compute_price_hike_pct(1.99, 2.99) is None  # +1 EUR < 5 EUR delta
    assert compute_price_hike_pct(0.0, 50.0) is None
    assert compute_price_hike_pct(None, 50.0) is None


async def test_orchestrator_flags_price_hike_and_creates_free_trial_cancel_reminder(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        # Prior Endesa bill of 60 EUR
        await db.create_document(
            "email", "05_Vivienda_y_Suministros", "Factura luz nov", "Endesa",
            "2026-11-28", 60.0, "EUR", "2026-12-05", None, "d-old", None, "Luz", "Endesa luz",
        )

        # Two new emails: Endesa jumps 60 -> 84 EUR (+40%), Google One free trial ends Jan 10
        gmail = MagicMock()
        gmail.fetch_recent_messages = AsyncMock(
            side_effect=[
                [
                    EmailMessage(message_id="m-endesa", thread_id="t1", source_box="inbox", sender="a@endesa.es", subject="Factura dic", body_text="84 EUR"),
                    EmailMessage(message_id="m-trial", thread_id="t2", source_box="inbox", sender="a@google.com", subject="Prueba gratuita", body_text="9.99 EUR"),
                ],
                [],
            ]
        )
        gmail.apply_label = AsyncMock()
        ai = MagicMock(
            analyze_email=AsyncMock(
                side_effect=[
                    TriageResult(
                        classification="action_needed", detected_language="es", sender_org="Endesa",
                        category="05_Vivienda_y_Suministros", urgency="medium",
                        title_es="Factura luz diciembre", summary_es="Tu factura de luz es de 84 euros.",
                        amount=84.0, currency="EUR", due_date="2027-01-05",
                    ),
                    TriageResult(
                        classification="info_archive_only", detected_language="es", sender_org="Google One",
                        category="09_Suscripciones_y_Compras", urgency="medium",
                        title_es="Fin prueba gratuita Google One", summary_es="Se cobrará pronto si no cancelas.",
                        amount=9.99, currency="EUR", due_date="2027-01-10",
                        is_subscription_renewal=True, is_free_trial=True,
                    ),
                ]
            )
        )
        drive = MagicMock(
            upload_bytes=AsyncMock(return_value=("d-new", "https://d")),
            sync_finance_sheet=AsyncMock(return_value=("s-1", "https://s")),
        )
        notify = AsyncMock()
        orch = AdminOrchestrator(db=db, gmail=gmail, drive=drive, ai=ai, calendar=None, ha=None, notify_veruska=notify)
        await orch.poll_gmail_once(datetime(2026, 12, 28, 12, 0, tzinfo=MAD))

        # Hike badge passed to Veruska card for Endesa (+40%)
        first_notify_kwargs = notify.call_args_list[0].kwargs
        assert first_notify_kwargs.get("price_hike_pct") == 40

        # Trial cancellation task created 3 days before Jan 10 -> due Jan 7
        tasks = await db.list_active_tasks()
        trial_tasks = [t for t in tasks if t.get("task_kind") == "trial_cancel"]
        assert len(trial_tasks) == 1
        assert trial_tasks[0]["due_date"] == "2027-01-07"
    finally:
        await db.close()


async def test_monthly_spending_cmd_gastos_and_ha_monthly_sensor(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.create_document(
            "email", "05_Vivienda_y_Suministros", "Luz", "Endesa",
            "2026-12-10", 84.0, "EUR", None, None, "d1", None, "Luz", "Endesa",
        )
        await db.create_document(
            "email", "06_Facturas_y_Pagos", "Cuota", "Pepper",
            "2026-12-20", 41.88, "EUR", None, None, "d2", None, "Pepper", "Pepper",
        )
        await db.create_document(
            "email", "06_Facturas_y_Pagos", "Factura antigua", "Pepper",
            "2026-11-15", 50.0, "EUR", None, None, "d3", None, "Pepper", "Pepper",
        )
        monthly = await db.get_monthly_spending("2026-12")
        assert monthly["total_eur"] == 125.88
        assert len(monthly["by_category"]) == 2

        settings = MagicMock(
            veruska_telegram_id=111, karim_telegram_id=222, timezone="Europe/Madrid",
            enable_voice_replies=False, is_authorized_user=lambda cid: cid in (111, 222),
        )
        assistant = TelegramAssistant(settings, db, MagicMock(), MagicMock(), MagicMock(), None, MagicMock())
        u = MagicMock()
        u.effective_user.id = 111
        u.message.reply_text = AsyncMock()
        await assistant.cmd_gastos(u, MagicMock())
        reply = u.message.reply_text.call_args.args[0]
        assert "125.88" in reply
        assert "EUR" in reply

        # HA monthly spend sensor pushed alongside other dashboard sensors
        posted: dict[str, dict] = {}

        async def _fake_post(url: str, **kwargs):
            entity = url.rsplit("/", 1)[-1]
            posted[entity] = kwargs["json"]
            resp = MagicMock()
            resp.raise_for_status = MagicMock()
            return resp

        fake_http = MagicMock(post=AsyncMock(side_effect=_fake_post))
        ha = HomeAssistantBridge("http://supervisor/core/api", "tok", http_client=fake_http)
        ok = await ha.publish_dashboard_sensors([], monthly_spend_eur=125.88)
        assert ok is True
        assert posted["sensor.veruska_depenses_mois_eur"]["state"] == "125.88"
    finally:
        await db.close()
