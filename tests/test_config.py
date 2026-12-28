import json
from pathlib import Path

from veruska_bot.config import load_settings
from veruska_bot.models import DRIVE_CATEGORIES, TriageResult


def test_load_settings_from_ha_options_json(tmp_path: Path, monkeypatch):
    options = tmp_path / "options.json"
    options.write_text(
        json.dumps(
            {
                "telegram_bot_token": "tg-token",
                "veruska_telegram_id": 111111,
                "karim_telegram_id": 222222,
                "gemini_api_key": "gem-key",
                "gemini_model": "gemini-2.5-flash",
                "ha_todo_entity": "todo.cosas_que_hacer_urgente",
                "enable_alexa_alerts": False,
                "karim_weekly_digest": True,
            }
        )
    )
    monkeypatch.setenv("SUPERVISOR_TOKEN", "sup-secret")
    s = load_settings(options_path=options)
    assert s.timezone == "Europe/Madrid"
    assert s.quiet_start_hour == 9
    assert s.quiet_end_hour == 20
    assert s.quiet_end_minute == 30
    assert s.initial_lookback_days == 7
    assert s.gmail_poll_interval_seconds == 180
    assert s.ha_base_url == "http://supervisor/core/api"
    assert s.ha_token == "sup-secret"
    assert s.is_authorized_user(111111) is True
    assert s.is_authorized_user(999999) is False


def test_load_settings_from_env_file_fallback(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "TELEGRAM_BOT_TOKEN=env-tg\n"
        "VERUSKA_TELEGRAM_ID=101\n"
        "KARIM_TELEGRAM_ID=202\n"
        "GEMINI_API_KEY=env-gem\n"
        "HA_URL=http://ha.local:8123/api\n"
        "HA_TOKEN=ha-tok\n"
    )
    s = load_settings(options_path=tmp_path / "nonexistent.json", env_file=env_file)
    assert s.telegram_bot_token == "env-tg"
    assert s.ha_base_url == "http://ha.local:8123/api"
    assert s.ha_token == "ha-tok"


def test_triage_result_coerces_invalid_due_date_and_categories():
    assert len(DRIVE_CATEGORIES) == 11
    assert "03_Ayuntamiento_y_Generalitat" in DRIVE_CATEGORIES
    res = TriageResult(
        classification="action_needed",
        detected_language="ca",
        sender_org="Ajuntament de Barcelona",
        category="03_Ayuntamiento_y_Generalitat",
        urgency="high",
        title_es="IBI 2026",
        summary_es="Recibo anual del impuesto municipal.",
        due_date="not-a-date",
    )
    assert res.due_date is None

    res_unknown_cat = TriageResult(
        classification="info_archive_only",
        detected_language="es",
        sender_org="Tienda",
        category="Unknown_Folder",
        urgency="low",
        title_es="Ticket",
        summary_es="Compra normal.",
        due_date="2027-01-15",
    )
    assert res_unknown_cat.category == "10_Otros_Documentos"
    assert res_unknown_cat.due_date == "2027-01-15"
