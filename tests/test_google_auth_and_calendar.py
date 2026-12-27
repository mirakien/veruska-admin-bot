from pathlib import Path
from unittest.mock import MagicMock

import pytest
from google.auth.exceptions import RefreshError

from veruska_bot.calendar_sync import CalendarSync
from veruska_bot.db import Database
from veruska_bot.google_auth import GOOGLE_SCOPES, GoogleAuthError, GoogleAuthManager
from veruska_bot.models import CalendarEventData


def test_google_scopes_minimal_and_missing_token_raises(tmp_path: Path):
    assert "https://www.googleapis.com/auth/gmail.modify" in GOOGLE_SCOPES
    assert "https://www.googleapis.com/auth/drive.file" in GOOGLE_SCOPES
    assert "https://www.googleapis.com/auth/calendar.events" in GOOGLE_SCOPES
    assert len(GOOGLE_SCOPES) == 3
    mgr = GoogleAuthManager(tmp_path / "missing.json")
    with pytest.raises(GoogleAuthError):
        mgr.get_credentials()


def test_invalid_grant_raises_google_auth_error(tmp_path: Path, monkeypatch):
    token_file = tmp_path / "google_token.json"
    token_file.write_text("{}")
    fake_creds = MagicMock(valid=False, expired=True, refresh_token="rt")
    fake_creds.refresh.side_effect = RefreshError("invalid_grant")
    monkeypatch.setattr(
        "veruska_bot.google_auth.Credentials.from_authorized_user_file",
        lambda *a, **kw: fake_creds,
    )
    mgr = GoogleAuthManager(token_file)
    with pytest.raises(GoogleAuthError, match="invalid_grant"):
        mgr.get_credentials()


def test_valid_refresh_persists_updated_token(tmp_path: Path, monkeypatch):
    token_file = tmp_path / "google_token.json"
    token_file.write_text("{}")
    fake_creds = MagicMock(valid=False, expired=True, refresh_token="rt")
    fake_creds.to_json.return_value = '{"token": "new-tok"}'
    monkeypatch.setattr(
        "veruska_bot.google_auth.Credentials.from_authorized_user_file",
        lambda *a, **kw: fake_creds,
    )
    mgr = GoogleAuthManager(token_file)
    creds = mgr.get_credentials()
    assert creds is fake_creds
    assert '"new-tok"' in token_file.read_text()


async def test_calendar_sync_creates_once_with_reminders(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        client = MagicMock()
        client.events.return_value.insert.return_value.execute.return_value = {"id": "evt-42"}
        sync = CalendarSync(client, db)
        ev = CalendarEventData(
            title="Cita CatSalut",
            start_iso="2027-01-12T10:00:00+01:00",
            end_iso="2027-01-12T10:30:00+01:00",
            location="CAP Raval",
        )
        first = await sync.create_event_if_new("email:msg-9", ev)
        second = await sync.create_event_if_new("email:msg-9", ev)
        assert first == "evt-42"
        assert second is None
        assert client.events.return_value.insert.call_count == 1
        body = client.events.return_value.insert.call_args.kwargs["body"]
        assert body["reminders"]["overrides"] == [
            {"method": "popup", "minutes": 1440},
            {"method": "popup", "minutes": 120},
        ]
    finally:
        await db.close()
