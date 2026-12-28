from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from telegram.ext import ApplicationBuilder

from veruska_bot.ai_engine import AIEngine
from veruska_bot.calendar_sync import CalendarSync
from veruska_bot.config import load_settings
from veruska_bot.db import Database
from veruska_bot.drive_archiver import DriveArchiver
from veruska_bot.esemtia_ical import sync_esemtia_ical_feed
from veruska_bot.gmail_service import GmailService
from veruska_bot.google_auth import GoogleAuthError, GoogleAuthManager, GoogleTransientError
from veruska_bot.ha_bridge import HomeAssistantBridge
from veruska_bot.orchestrator import AdminOrchestrator
from veruska_bot.scheduler import SchedulerEngine
from veruska_bot.telegram_bot import TelegramAssistant

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
# Prevent Telegram bot token from appearing in HTTP request INFO logs
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpx2").setLevel(logging.WARNING)
logger = logging.getLogger("veruska_bot")


def sync_google_token_option(token_path: Path, token_json_option: str | None) -> bool:
    """Write google_token_json HA add-on option to disk if missing or refresh_token changed."""
    raw = (token_json_option or "").strip()
    if not raw:
        return False
    try:
        incoming = json.loads(raw)
    except json.JSONDecodeError:
        logger.error("Option google_token_json invalide (JSON malformé).")
        return False

    if token_path.exists():
        try:
            existing = json.loads(token_path.read_text(encoding="utf-8"))
            if existing.get("refresh_token") == incoming.get("refresh_token") and existing.get("refresh_token"):
                return False
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("Rewriting existing google_token.json: %s", exc)

    token_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = token_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(incoming), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(token_path)
    return True


async def reset_failures_if_model_changed(db: Database, current_model: str) -> bool:
    """Clear dead-lettered email failures when the configured Gemini model changes (or on first model tracking)."""
    prev = await db.get_state("last_gemini_model")
    if prev != current_model:
        await db.clear_email_failures()
        await db.set_state("last_gemini_model", current_model)
        return True
    return False


def build_telegram_application(token: str):
    """Build Telegram Application with concurrent updates so /scan never blocks button clicks."""
    return ApplicationBuilder().token(token).concurrent_updates(True).build()


def _build_google_services(auth: GoogleAuthManager, db: Database, timezone: str):
    gmail = GmailService(auth.build_service("gmail", "v1"))
    drive = DriveArchiver(auth.build_service("drive", "v3"))
    calendar = CalendarSync(auth.build_service("calendar", "v3"), db, timezone=timezone)
    return gmail, drive, calendar


async def run_bot() -> None:
    settings = load_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    sync_google_token_option(settings.google_token_path, settings.google_token_json)
    tz = ZoneInfo(settings.timezone)

    db = Database(settings.db_path)
    await db.connect()
    if await reset_failures_if_model_changed(db, settings.gemini_model):
        logger.info("Gemini model changed to %s: cleared previous email failure counters.", settings.gemini_model)

    ai = AIEngine(api_key=settings.gemini_api_key, model=settings.gemini_model)
    ha = (
        HomeAssistantBridge(
            base_url=settings.ha_base_url,
            token=settings.ha_token,
            todo_entity=settings.ha_todo_entity,
            alexa_notify_service=settings.ha_alexa_notify_service,
            enable_alexa=settings.enable_alexa_alerts,
        )
        if settings.ha_base_url and settings.ha_token
        else None
    )

    auth = GoogleAuthManager(settings.google_token_path)
    gmail: GmailService | None = None
    drive: DriveArchiver | None = None
    calendar: CalendarSync | None = None
    orchestrator: AdminOrchestrator | None = None
    loaded_token_mtime: float | None = None

    assistant = TelegramAssistant(
        settings=settings,
        db=db,
        gmail=None,
        drive=None,
        ai=ai,
        ha=ha,
        orchestrator=None,
    )

    scheduler = SchedulerEngine(
        db=db,
        ha_bridge=ha,
        notify_veruska=assistant.send_veruska_reminder,
        notify_karim=assistant.send_karim_alert,
        send_veruska_digest=assistant.send_veruska_weekly_digest,
        send_karim_digest=assistant.send_karim_weekly_digest,
        send_veruska_morning=assistant.send_veruska_morning_brief,
        send_veruska_expiry=assistant.send_veruska_expiry_alert,
        send_veruska_followup=assistant.send_veruska_email_followup,
        karim_weekly_digest=settings.karim_weekly_digest,
        enable_morning_brief=settings.enable_morning_brief,
        timezone=settings.timezone,
    )

    app = build_telegram_application(settings.telegram_bot_token)
    assistant.register_handlers(app)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    async def ensure_google_ready(now: datetime) -> bool:
        nonlocal gmail, drive, calendar, orchestrator, loaded_token_mtime
        try:
            current_mtime = auth.token_mtime()
            await asyncio.to_thread(auth.get_credentials)
            token_changed = current_mtime != loaded_token_mtime
            if gmail is None or drive is None or orchestrator is None or token_changed:
                gmail, drive, calendar = await asyncio.to_thread(
                    _build_google_services, auth, db, settings.timezone
                )
                orchestrator = AdminOrchestrator(
                    db=db,
                    gmail=gmail,
                    drive=drive,
                    ai=ai,
                    calendar=calendar,
                    ha=ha,
                    notify_veruska=assistant.send_veruska_new_item,
                    notify_karim_school=assistant.send_karim_school_alert,
                    lookback_days=settings.initial_lookback_days,
                    timezone=settings.timezone,
                )
                assistant.gmail = gmail
                assistant.drive = drive
                assistant.orchestrator = orchestrator
                scheduler.gmail = gmail
                loaded_token_mtime = auth.token_mtime()
            return True
        except GoogleAuthError as exc:
            logger.error("Google OAuth permanent error: %s", exc)
            await scheduler.report_poll_result(False, str(exc), now, immediate_alert=True)
            return False
        except GoogleTransientError as exc:
            logger.warning("Google OAuth transient error: %s", exc)
            await scheduler.report_poll_result(False, str(exc), now, immediate_alert=False)
            return False

    async def gmail_loop() -> None:
        while not stop_event.is_set():
            now = datetime.now(tz)
            try:
                if await ensure_google_ready(now) and orchestrator is not None:
                    stats = await orchestrator.poll_gmail_once(now)
                    logger.info("Gmail poll done: %s", stats)
                    if (
                        stats["errors"] > 0
                        and stats["processed"] == 0
                        and stats["ignored"] == 0
                    ):
                        await scheduler.report_poll_result(
                            False,
                            f"Échec analyse Gemini ({stats['last_error']})",
                            now,
                        )
                    else:
                        await scheduler.report_poll_result(True, None, now)
            except GoogleAuthError as exc:
                await scheduler.report_poll_result(False, str(exc), now, immediate_alert=True)
            except Exception as exc:
                logger.exception("Gmail poll loop error")
                await scheduler.report_poll_result(False, str(exc), now)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=settings.gmail_poll_interval_seconds)
            except TimeoutError:
                pass

    async def scheduler_loop() -> None:
        while not stop_event.is_set():
            now = datetime.now(tz)
            try:
                tick_stats = await scheduler.run_reminder_and_escalation_tick(now)
                await scheduler.run_morning_brief_if_due(now)
                await scheduler.run_expiry_alerts(now)
                await scheduler.run_sent_email_followups(now)
                await scheduler.run_weekly_digest_if_due(now)
                if settings.esemtia_ical_url:
                    last_ical = await db.get_state("last_esemtia_ical_sync")
                    should_sync_ical = True
                    if last_ical:
                        try:
                            elapsed_s = (now - datetime.fromisoformat(last_ical)).total_seconds()
                            should_sync_ical = elapsed_s >= 3600
                        except (ValueError, TypeError):
                            should_sync_ical = True
                    if should_sync_ical:
                        synced = await sync_esemtia_ical_feed(
                            settings.esemtia_ical_url,
                            db,
                            calendar,
                            now,
                            timezone=settings.timezone,
                        )
                        # Only advance hourly throttle if fetch succeeded AND calendar was ready
                        if synced is not None and calendar is not None:
                            await db.set_state("last_esemtia_ical_sync", now.isoformat())
                if ha is not None:
                    monthly = await db.get_monthly_spending(now.strftime("%Y-%m"))
                    await ha.publish_dashboard_sensors(
                        await db.list_active_tasks(),
                        monthly_spend_eur=monthly["total_eur"],
                    )
                if tick_stats.get("ha_synced", 0) > 0 and orchestrator is not None:
                    await orchestrator.refresh_dashboards()
            except Exception:
                logger.exception("Scheduler tick error")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=300)
            except TimeoutError:
                pass

    await app.initialize()
    await app.start()
    await TelegramAssistant.register_bot_commands(app.bot)
    assert app.updater is not None
    await app.updater.start_polling(drop_pending_updates=False)
    logger.info("Assistant Admin Veruska démarré (long-polling actif).")

    bg_tasks = [
        asyncio.create_task(gmail_loop(), name="gmail_loop"),
        asyncio.create_task(scheduler_loop(), name="scheduler_loop"),
    ]
    await stop_event.wait()

    for t in bg_tasks:
        t.cancel()
    await asyncio.gather(*bg_tasks, return_exceptions=True)
    await app.updater.stop()
    await app.stop()
    await app.shutdown()
    if ha is not None:
        await ha.close()
    await db.close()


def main() -> None:
    asyncio.run(run_bot())


if __name__ == "__main__":
    main()
