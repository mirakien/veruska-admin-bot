from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

from veruska_bot.db import Database
from veruska_bot.scheduler import (
    SchedulerEngine,
    build_privacy_safe_alexa_morning_message,
)

MAD = ZoneInfo("Europe/Madrid")


def test_alexa_morning_message_never_exposes_amounts_ibans_or_nie():
    items = [
        {
            "title_es": "Pagar cuota Pepper 41.88 EUR IBAN ES9121000418450200051332 NIE Y1234567X",
            "amount": 41.88,
            "currency": "EUR",
            "task_kind": "action",
            "urgency": "high",
        },
        {
            "title_es": "Cita médica CAP",
            "amount": None,
            "task_kind": "appointment",
            "urgency": "medium",
        },
    ]
    msg = build_privacy_safe_alexa_morning_message(items)
    assert "Veruska" in msg
    assert "Telegram" in msg
    assert "41.88" not in msg
    assert "EUR" not in msg
    assert "€" not in msg
    assert "ES91" not in msg
    assert "Y1234567X" not in msg


async def test_morning_brief_triggers_alexa_best_effort_and_respects_hours(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        await db.create_task(
            None, "Cita CAP", "Llevar TSI", "01_Salud_y_Seguros", "high",
            None, None, "2026-12-28", task_kind="appointment",
        )
        send_morning = AsyncMock()
        ha = MagicMock(send_alexa_alert=AsyncMock(side_effect=RuntimeError("Alexa offline")))
        sched = SchedulerEngine(
            db, ha, AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock(),
            send_veruska_morning=send_morning,
            enable_morning_brief=True,
        )

        # 08:00 -> too early, neither Telegram nor Alexa fires
        assert await sched.run_morning_brief_if_due(datetime(2026, 12, 28, 8, 0, tzinfo=MAD)) is False
        assert send_morning.await_count == 0
        assert ha.send_alexa_alert.await_count == 0

        # 09:45 -> Telegram succeeds even though Alexa raises!
        assert await sched.run_morning_brief_if_due(datetime(2026, 12, 28, 9, 45, tzinfo=MAD)) is True
        assert send_morning.await_count == 1
        assert ha.send_alexa_alert.await_count == 1
        spoken = ha.send_alexa_alert.call_args.args[0]
        assert "Buenos días Veruska" in spoken
    finally:
        await db.close()
