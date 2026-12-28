from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
from pydantic import BaseModel, Field


class Settings(BaseModel):
    """Typed runtime configuration loaded from HA /data/options.json or .env."""

    telegram_bot_token: str
    veruska_telegram_id: int
    karim_telegram_id: int
    gemini_api_key: str
    gemini_model: str = "gemini-helium"
    google_token_json: str | None = None

    timezone: str = "Europe/Madrid"
    quiet_start_hour: int = 9
    quiet_start_minute: int = 0
    quiet_end_hour: int = 20
    quiet_end_minute: int = 30
    initial_lookback_days: int = 7
    gmail_poll_interval_seconds: int = 180

    ha_base_url: str | None = None
    ha_token: str | None = None
    ha_todo_entity: str = "todo.cosas_que_hacer_urgente"
    enable_alexa_alerts: bool = False
    ha_alexa_notify_service: str | None = None
    karim_weekly_digest: bool = True
    enable_voice_replies: bool = True
    enable_morning_brief: bool = True
    esemtia_ical_url: str | None = None

    data_dir: Path = Field(default_factory=lambda: Path("/data") if Path("/data").exists() else Path("data"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "bot.db"

    @property
    def google_token_path(self) -> Path:
        return self.data_dir / "google_token.json"

    def is_authorized_user(self, chat_id: int) -> bool:
        return chat_id in (self.veruska_telegram_id, self.karim_telegram_id)


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes", "on")
    return bool(val)


def load_settings(
    options_path: Path | None = None,
    env_file: Path | None = None,
) -> Settings:
    """Load settings from Home Assistant options.json with environment/.env fallback."""
    merged: dict[str, Any] = {}

    env_path = env_file if env_file is not None else Path(".env")
    if env_path.exists():
        for k, v in dotenv_values(env_path).items():
            if v is not None and v != "":
                merged[k.lower()] = v

    opt_path = options_path if options_path is not None else Path("/data/options.json")
    if opt_path.exists():
        raw_options = json.loads(opt_path.read_text(encoding="utf-8"))
        for k, v in raw_options.items():
            if v is not None and v != "":
                merged[k.lower()] = v

    env_map = {
        "TELEGRAM_BOT_TOKEN": "telegram_bot_token",
        "VERUSKA_TELEGRAM_ID": "veruska_telegram_id",
        "KARIM_TELEGRAM_ID": "karim_telegram_id",
        "GEMINI_API_KEY": "gemini_api_key",
        "GEMINI_MODEL": "gemini_model",
        "GOOGLE_TOKEN_JSON": "google_token_json",
        "TIMEZONE": "timezone",
        "INITIAL_LOOKBACK_DAYS": "initial_lookback_days",
        "GMAIL_POLL_INTERVAL_SECONDS": "gmail_poll_interval_seconds",
        "HA_URL": "ha_base_url",
        "HA_BASE_URL": "ha_base_url",
        "HA_TOKEN": "ha_token",
        "HA_TODO_ENTITY": "ha_todo_entity",
        "ENABLE_ALEXA_ALERTS": "enable_alexa_alerts",
        "HA_ALEXA_NOTIFY_SERVICE": "ha_alexa_notify_service",
        "KARIM_WEEKLY_DIGEST": "karim_weekly_digest",
        "ENABLE_VOICE_REPLIES": "enable_voice_replies",
        "ENABLE_MORNING_BRIEF": "enable_morning_brief",
        "ESEMTIA_ICAL_URL": "esemtia_ical_url",
        "DATA_DIR": "data_dir",
    }
    for env_key, field_name in env_map.items():
        val = os.environ.get(env_key)
        if val is not None and val != "":
            merged[field_name] = val

    # Map HA_URL from .env if present
    if "ha_url" in merged and "ha_base_url" not in merged:
        merged["ha_base_url"] = merged.pop("ha_url")

    supervisor_token = os.environ.get("SUPERVISOR_TOKEN")
    if supervisor_token:
        merged.setdefault("ha_base_url", "http://supervisor/core/api")
        merged.setdefault("ha_token", supervisor_token)

    for bool_field in (
        "enable_alexa_alerts",
        "karim_weekly_digest",
        "enable_voice_replies",
        "enable_morning_brief",
    ):
        if bool_field in merged:
            merged[bool_field] = _parse_bool(merged[bool_field])

    if "data_dir" in merged:
        merged["data_dir"] = Path(merged["data_dir"])

    return Settings(**merged)
