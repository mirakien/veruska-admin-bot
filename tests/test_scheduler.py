from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from veruska_bot.db import Database
from veruska_bot.scheduler import (
    SchedulerEngine,
    compute_daytime_grace_until,
    is_within_quiet_daytime,
)

MAD = ZoneInfo("Europe/Madrid")


def test_daytime_grace_window_pauses_overnight():
    # Created at 19:00 -> 1.5h left until 20:30, remaining 4.5h next morning from 09:00 -> 13:30
    created = datetime(2026, 12, 27, 19, 0, tzinfo=MAD)
    grace_end = compute_daytime_grace_until(created, grace_hours=6)
    assert grace_end == datetime(2026, 12, 28, 13, 30, tzinfo=MAD)
    assert is_within_quiet_daytime(datetime(2026, 12, 27, 23, 0, tzinfo=MAD)) is False
    assert is_within_quiet_daytime(datetime(2026, 12, 28, 10, 0, tzinfo=MAD)) is True


async def test_escalation_respects_grace_then_bypasses_snooze_on_urgent(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        grace = datetime(2026, 12, 28, 15, 0, tzinfo=MAD).isoformat()
        tid = await db.create_task(
            None,
            "Factura urgente",
            "Pagar ya",
            "06_Facturas_y_Pagos",
            "high",
            90.0,
            "EUR",
            "2026-12-29",
            grace_until=grace,
        )
        await db.update_task_status(tid, "snoozed", snooze_until="2026-12-31T10:00:00+01:00")

        n_ver, n_kar = AsyncMock(), AsyncMock()
        sched = SchedulerEngine(db, None, n_ver, n_kar, AsyncMock(), AsyncMock())

        # Before grace_until -> no escalation
        await sched.run_reminder_and_escalation_tick(datetime(2026, 12, 28, 12, 0, tzinfo=MAD))
        assert n_kar.await_count == 0

        # After grace_until -> escalates to Karim EVEN THOUGH Veruska snoozed it, and does not double-escalate
        await sched.run_reminder_and_escalation_tick(datetime(2026, 12, 28, 16, 0, tzinfo=MAD))
        await sched.run_reminder_and_escalation_tick(datetime(2026, 12, 28, 17, 0, tzinfo=MAD))
        assert n_kar.await_count == 1
        assert n_ver.await_count == 0  # Veruska stays snoozed
    finally:
        await db.close()


async def test_undated_urgent_escalates_after_48h_and_watchdog_alerts_after_30m(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.create_task(
            None,
            "Cuenta bloqueada",
            "Llamar banco",
            "04_Banco_y_Finanzas",
            "critical",
            None,
            None,
            None,
            created_at="2026-12-25T10:00:00+01:00",
        )
        n_kar = AsyncMock()
        sched = SchedulerEngine(db, None, AsyncMock(), n_kar, AsyncMock(), AsyncMock())

        await sched.run_reminder_and_escalation_tick(datetime(2026, 12, 27, 11, 0, tzinfo=MAD))
        assert n_kar.await_count == 1

        # Watchdog: first error starts timer, >30 min triggers single alert
        t0 = datetime(2026, 12, 27, 12, 0, tzinfo=MAD)
        assert await sched.report_poll_result(False, "timeout", t0) is False
        assert await sched.report_poll_result(False, "timeout", datetime(2026, 12, 27, 12, 35, tzinfo=MAD)) is True
        assert await sched.report_poll_result(False, "timeout", datetime(2026, 12, 27, 12, 40, tzinfo=MAD)) is False
        # Recovery resets watchdog
        assert await sched.report_poll_result(True, None, datetime(2026, 12, 27, 12, 45, tzinfo=MAD)) is False
    finally:
        await db.close()


async def test_sunday_digest_runs_once_per_week(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        v_dig, k_dig = AsyncMock(), AsyncMock()
        sched = SchedulerEngine(db, None, AsyncMock(), AsyncMock(), v_dig, k_dig, karim_weekly_digest=True)
        # 2026-12-27 is Sunday
        assert await sched.run_weekly_digest_if_due(datetime(2026, 12, 27, 18, 0, tzinfo=MAD)) is False
        assert await sched.run_weekly_digest_if_due(datetime(2026, 12, 27, 19, 5, tzinfo=MAD)) is True
        assert await sched.run_weekly_digest_if_due(datetime(2026, 12, 27, 19, 30, tzinfo=MAD)) is False
        assert v_dig.await_count == 1 and k_dig.await_count == 1
    finally:
        await db.close()
