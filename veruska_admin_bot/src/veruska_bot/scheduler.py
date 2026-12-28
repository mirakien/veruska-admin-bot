from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from veruska_bot.db import Database
from veruska_bot.ha_bridge import HomeAssistantBridge

logger = logging.getLogger(__name__)

QUIET_START = time(9, 0)
QUIET_END = time(20, 30)


def is_within_quiet_daytime(now: datetime, timezone: str = "Europe/Madrid") -> bool:
    """True when local Europe/Madrid time is within 09:00–20:30."""
    local = now.astimezone(ZoneInfo(timezone))
    t = local.time().replace(tzinfo=None)
    return QUIET_START <= t <= QUIET_END


def compute_daytime_grace_until(
    created_at: datetime,
    grace_hours: int = 6,
    timezone: str = "Europe/Madrid",
) -> datetime:
    """Count `grace_hours` strictly inside daytime quiet window 09:00–20:30."""
    tz = ZoneInfo(timezone)
    cursor = created_at.astimezone(tz)
    remaining = timedelta(hours=grace_hours)

    while remaining > timedelta(0):
        day_start = datetime.combine(cursor.date(), QUIET_START, tzinfo=tz)
        day_end = datetime.combine(cursor.date(), QUIET_END, tzinfo=tz)
        if cursor < day_start:
            cursor = day_start
        elif cursor >= day_end:
            cursor = datetime.combine(cursor.date() + timedelta(days=1), QUIET_START, tzinfo=tz)
            continue

        available = day_end - cursor
        if remaining <= available:
            return cursor + remaining
        remaining -= available
        cursor = datetime.combine(cursor.date() + timedelta(days=1), QUIET_START, tzinfo=tz)

    return cursor


def _parse_iso(ts: str | None, tz: ZoneInfo) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def business_days_elapsed(start_dt: datetime, end_dt: datetime) -> int:
    """Count weekdays (Mon-Fri) strictly after start_dt.date() up to end_dt.date()."""
    start_d = start_dt.date()
    end_d = end_dt.date()
    if end_d <= start_d:
        return 0
    count = 0
    cursor = start_d + timedelta(days=1)
    while cursor <= end_d:
        if cursor.weekday() < 5:
            count += 1
        cursor += timedelta(days=1)
    return count


def build_privacy_safe_alexa_morning_message(items: list[dict[str, Any]]) -> str:
    """Build a calm, privacy-safe Spanish Alexa cue (never reads amounts, IBANs, or IDs aloud)."""
    if not items:
        return ""
    has_appt = any(
        str(t.get("task_kind") or "") in ("appointment", "prep_reminder") for t in items
    )
    other_cnt = sum(
        1 for t in items if str(t.get("task_kind") or "") not in ("appointment", "prep_reminder")
    )
    if has_appt and other_cnt > 0:
        return (
            "Buenos días Veruska. Hoy tienes una cita importante y asuntos pendientes "
            "en tu Telegram. ¡Que tengas un buen día!"
        )
    if has_appt:
        return (
            "Buenos días Veruska. Hoy tienes una cita o recordatorio importante. "
            "Revisa tu Telegram para ver los papeles que necesitas. ¡Que tengas un buen día!"
        )
    n = len(items)
    noun = "asunto importante" if n == 1 else "asuntos importantes"
    return f"Buenos días Veruska. Hoy tienes {n} {noun} en tu Telegram. ¡Que tengas un buen día!"


class SchedulerEngine:
    """Handles reminders, grace windows, Karim safety-net escalations, digests, and watchdog."""

    def __init__(
        self,
        db: Database,
        ha_bridge: HomeAssistantBridge | None,
        notify_veruska: Callable[..., Awaitable[Any]],
        notify_karim: Callable[..., Awaitable[Any]],
        send_veruska_digest: Callable[..., Awaitable[Any]],
        send_karim_digest: Callable[..., Awaitable[Any]],
        send_veruska_morning: Callable[..., Awaitable[Any]] | None = None,
        send_veruska_expiry: Callable[..., Awaitable[Any]] | None = None,
        send_veruska_followup: Callable[..., Awaitable[Any]] | None = None,
        gmail: Any = None,
        karim_weekly_digest: bool = True,
        enable_morning_brief: bool = True,
        timezone: str = "Europe/Madrid",
    ) -> None:
        self.db = db
        self.ha = ha_bridge
        self.notify_veruska = notify_veruska
        self.notify_karim = notify_karim
        self.send_veruska_digest = send_veruska_digest
        self.send_karim_digest = send_karim_digest
        self.send_veruska_morning = send_veruska_morning
        self.send_veruska_expiry = send_veruska_expiry
        self.send_veruska_followup = send_veruska_followup
        self.gmail = gmail
        self.karim_weekly_digest = karim_weekly_digest
        self.enable_morning_brief = enable_morning_brief
        self.timezone = timezone

    async def run_reminder_and_escalation_tick(self, now: datetime) -> dict[str, int]:
        tz = ZoneInfo(self.timezone)
        local_now = now.astimezone(tz)
        stats = {"ha_synced": 0, "reminders": 0, "escalations": 0, "alexa": 0}

        if self.ha is not None:
            synced = await self.ha.sync_completions_from_ha(self.db)
            stats["ha_synced"] = len(synced)

        if not is_within_quiet_daytime(local_now, self.timezone):
            return stats

        active_tasks = await self.db.list_active_tasks()
        today = local_now.date()

        for task in active_tasks:
            tid = int(task["id"])
            status = str(task["status"])
            urgency = str(task["urgency"])
            due_str = task.get("due_date")
            due_dt: date | None = date.fromisoformat(due_str[:10]) if due_str else None

            # 0. Deferred nighttime initial alert delivery once daytime starts
            if status == "pending" and task.get("needs_initial_alert"):
                try:
                    await self.notify_veruska(task=task, stage="INITIAL_ALERT")
                    await self.db.clear_task_initial_alert(tid)
                    stats["reminders"] += 1
                    continue
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed sending deferred initial alert for task %s: %s", tid, exc)

            # 1. Snooze wake-up
            snooze_until = _parse_iso(task.get("snooze_until"), tz)
            if status == "snoozed" and snooze_until and local_now >= snooze_until:
                try:
                    await self.notify_veruska(task=task, stage="SNOOZE_WAKEUP")
                    await self.db.update_task_status(tid, "pending", snooze_until=None)
                    status = "pending"
                    stats["reminders"] += 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed sending snooze wakeup for task %s: %s", tid, exc)

            # 2. Progressive Veruska reminders (only when pending, persist AFTER delivery)
            if status == "pending":
                stage = self._compute_reminder_stage(task, due_dt, today, local_now, tz)
                if stage and not await self.db.has_reminder_stage_sent(tid, stage):
                    try:
                        await self.notify_veruska(task=task, stage=stage)
                        await self.db.mark_reminder_stage_sent(tid, stage)
                        stats["reminders"] += 1
                        if (
                            stage == "D0"
                            and urgency == "critical"
                            and self.ha is not None
                            and 10 <= local_now.hour < 20
                        ):
                            sent = await self.ha.send_alexa_alert(
                                "Aviso importante para Veruska. Hoy vence un asunto urgente en tu Telegram."
                            )
                            if sent:
                                stats["alexa"] += 1
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Failed sending reminder %s for task %s: %s", stage, tid, exc)

            # 3. Discreet safety-net escalation to Karim (persist AFTER delivery succeeds)
            if (
                urgency in ("high", "critical")
                and not task.get("escalated_to_karim_at")
                and self._should_escalate_to_karim(task, due_dt, local_now, tz)
            ):
                try:
                    await self.notify_karim(task=task, reason="auto_escalation")
                    await self.db.mark_task_escalated(tid, local_now.isoformat())
                    stats["escalations"] += 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed escalating task %s to Karim: %s", tid, exc)

        return stats

    @staticmethod
    def _compute_reminder_stage(
        task: dict[str, Any],
        due_dt: date | None,
        today: date,
        local_now: datetime,
        tz: ZoneInfo,
    ) -> str | None:
        if task.get("task_kind") == "prep_reminder":
            # Eve prep reminder ("Mañana tienes...") should ONLY fire on the prep day itself
            return "D0" if (due_dt is not None and due_dt == today) else None

        if due_dt is not None:
            days_left = (due_dt - today).days
            if days_left < 0:
                return "OVERDUE"
            if days_left == 0:
                return "D0"
            if days_left == 1:
                return "D-1"
            if days_left <= 3:
                return "D-3"
            if days_left <= 7:
                return "D-7"
            return None

        created = _parse_iso(task.get("created_at"), tz)
        if created and (local_now - created) >= timedelta(days=3):
            return "UNDATED-3D"
        return None

    @staticmethod
    def _should_escalate_to_karim(
        task: dict[str, Any],
        due_dt: date | None,
        local_now: datetime,
        tz: ZoneInfo,
    ) -> bool:
        grace_until = _parse_iso(task.get("grace_until"), tz)
        if grace_until and local_now < grace_until:
            return False

        if due_dt is not None:
            # Escalate when <= 48h before end of due day (or overdue), EVEN IF Veruska snoozed it
            deadline_dt = datetime.combine(due_dt, time(20, 30), tzinfo=tz)
            return (deadline_dt - local_now) <= timedelta(hours=48)

        # Undated high/critical task -> escalate after 48h without resolution
        created = _parse_iso(task.get("created_at"), tz)
        return bool(created and (local_now - created) >= timedelta(hours=48))

    async def run_weekly_digest_if_due(self, now: datetime) -> bool:
        tz = ZoneInfo(self.timezone)
        local_now = now.astimezone(tz)
        # Sunday == 6, from 19:00 onwards
        if local_now.weekday() != 6 or local_now.hour < 19:
            return False
        iso_year, iso_week, _ = local_now.isocalendar()
        week_key = f"{iso_year}-W{iso_week:02d}"
        if await self.db.get_state("last_digest_week") == week_key:
            return False

        since_iso = (local_now - timedelta(days=7)).isoformat()
        weekly = await self.db.get_weekly_stats(since_iso)
        await self.send_veruska_digest(weekly)
        if self.karim_weekly_digest:
            await self.send_karim_digest(weekly)
        await self.db.set_state("last_digest_week", week_key)
        return True

    async def run_morning_brief_if_due(self, now: datetime) -> bool:
        """Send a calm 3-line morning brief at 09:30 ONLY on days with today/overdue items."""
        if not self.enable_morning_brief or self.send_veruska_morning is None:
            return False
        tz = ZoneInfo(self.timezone)
        local_now = now.astimezone(tz)
        t = local_now.time().replace(tzinfo=None)
        if not (time(9, 30) <= t <= time(11, 30)):
            return False
        today_iso = local_now.date().isoformat()
        if await self.db.get_state("last_morning_brief_date") == today_iso:
            return False

        items = await self.db.get_morning_brief_items(today_iso)
        if not items:
            return False
        try:
            await self.send_veruska_morning(items, today_iso)
            await self.db.set_state("last_morning_brief_date", today_iso)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed sending morning brief: %s", exc)
            return False

        if self.ha is not None:
            spoken = build_privacy_safe_alexa_morning_message(items)
            if spoken:
                try:
                    await self.ha.send_alexa_alert(spoken)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Best-effort Alexa morning alert failed: %s", exc)
        return True

    async def run_expiry_alerts(self, now: datetime) -> int:
        """Alert Veruska at 60, 30, and 7 days before document/contract/ID expiry."""
        if self.send_veruska_expiry is None:
            return 0
        tz = ZoneInfo(self.timezone)
        local_now = now.astimezone(tz)
        if not is_within_quiet_daytime(local_now, self.timezone):
            return 0

        today = local_now.date()
        sent_count = 0
        for doc in await self.db.list_expiring_documents():
            try:
                exp_d = date.fromisoformat(str(doc["expiry_date"])[:10])
            except ValueError:
                continue
            days_left = (exp_d - today).days
            if days_left < 0:
                stage = "EXP-EXPIRED"
            elif days_left <= 7:
                stage = "EXP-7"
            elif days_left <= 30:
                stage = "EXP-30"
            elif days_left <= 60:
                stage = "EXP-60"
            else:
                continue

            doc_id = int(doc["id"])
            if await self.db.has_expiry_stage_sent(doc_id, stage):
                continue
            try:
                await self.send_veruska_expiry(doc=doc, stage=stage, days_left=days_left)
                await self.db.mark_expiry_stage_sent(doc_id, stage)
                sent_count += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed sending expiry alert for doc %s: %s", doc_id, exc)
        return sent_count

    async def run_sent_email_followups(self, now: datetime, business_days: int = 5) -> int:
        """Remind Veruska once if a formal email sent by the bot has no reply after 5 business days."""
        if self.send_veruska_followup is None or self.gmail is None:
            return 0
        tz = ZoneInfo(self.timezone)
        local_now = now.astimezone(tz)
        if not is_within_quiet_daytime(local_now, self.timezone):
            return 0

        reminded = 0
        for draft in await self.db.list_watching_sent_drafts():
            sent_dt = _parse_iso(draft.get("sent_at"), tz)
            if sent_dt is None:
                continue
            did = int(draft["id"])
            thread_id = str(draft.get("sent_thread_id") or draft.get("gmail_thread_id") or "")
            sent_msg_id = str(draft.get("sent_message_id") or "")
            if not thread_id:
                continue
            try:
                if await self.gmail.has_external_reply(thread_id, sent_msg_id):
                    await self.db.update_draft_followup_status(did, "replied")
                    continue
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed checking thread %s for reply: %s", thread_id, exc)
                continue

            if business_days_elapsed(sent_dt, local_now) >= business_days:
                try:
                    await self.send_veruska_followup(draft=draft)
                    await self.db.update_draft_followup_status(did, "reminded")
                    reminded += 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed sending follow-up nudge for draft %s: %s", did, exc)
        return reminded

    async def report_poll_result(
        self,
        ok: bool,
        error_detail: str | None,
        now: datetime,
        immediate_alert: bool = False,
    ) -> bool:
        """Track Gmail/Google poll health; alert Karim immediately on auth errors or after >30 min."""
        tz = ZoneInfo(self.timezone)
        local_now = now.astimezone(tz)
        if ok:
            await self.db.set_state("last_healthy_poll", local_now.isoformat())
            await self.db.set_state("poll_error_since", "")
            await self.db.set_state("poll_watchdog_alerted", "")
            return False

        already_alerted = await self.db.get_state("poll_watchdog_alerted")
        if already_alerted:
            return False

        error_since_raw = await self.db.get_state("poll_error_since")
        if not error_since_raw:
            await self.db.set_state("poll_error_since", local_now.isoformat())
            error_since = local_now
        else:
            error_since = _parse_iso(error_since_raw, tz) or local_now

        elapsed = local_now - error_since
        if immediate_alert or elapsed >= timedelta(minutes=30):
            try:
                await self.notify_karim(
                    task=None,
                    reason="health_watchdog",
                    error_detail=error_detail or "Erreur répétée de connexion Google",
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed delivering watchdog alert to Karim: %s", exc)
                return False
            await self.db.set_state("poll_watchdog_alerted", local_now.isoformat())
            return True
        return False
