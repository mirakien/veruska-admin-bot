# Assistant Personnel Administratif Telegram (Veruska & Karim) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a complete, lightweight Telegram personal administrative assistant for Veruska (Barcelona, Spanish UI, automatic Catalan/admin translation, Gmail INBOX+TRASH capture, Google Drive archival, paper photo/PDF OCR, voice-to-formal-email replies, Google Calendar + Home Assistant integration) with a discreet French safety net for Karim, packaged as a Home Assistant OS local add-on (`aarch64`/`amd64`).

**Architecture:** Async Python 3.12+ application using `python-telegram-bot` (long-polling, zero open ports), `google-genai` (`gemini-2.5-flash` paid tier), Google Workspace APIs (`gmail.modify`, `drive.file`, `calendar.events`) for `votre-compte@gmail.com`, local SQLite + FTS5 in `/data/bot.db`, and Home Assistant Supervisor REST API (`http://supervisor/core/api`). Each external service is isolated behind an injectable async module so the entire system is deterministically unit- and integration-tested offline.

**Tech Stack:** Python 3.12+, `uv`, `pytest`, `pytest-asyncio`, `python-telegram-bot>=21.10`, `google-genai>=1.10`, `google-api-python-client`, `google-auth-oauthlib`, `pydantic>=2.10`, `aiosqlite>=0.20`, `httpx>=0.28`, `fpdf2>=2.8`.

**Spec:** `docs/superpowers/specs/2026-12-27-assistant-admin-veruska-design.md`

## Global Constraints

- Runtime: Python 3.12+, lightweight (~50–100 MB RAM), multi-arch Docker (`aarch64` / `amd64`) for Home Assistant OS 18.5 local add-on.
- Timezone: `Europe/Madrid` everywhere; quiet hours `09:00–20:30` for scheduled reminders, 6h daytime grace-window countdown, and optional Alexa alerts.
- Languages: 100% simple, warm Spanish (`es`) for Veruska; French (`fr`) for Karim's safety-net messages; formal Catalan or formal Spanish for drafted outgoing replies depending on recipient.
- Security: Strict Telegram user allowlist (`VERUSKA_TELEGRAM_ID`, `KARIM_TELEGRAM_ID`); unauthorized users silently ignored; zero secrets committed to Git; persistent data in `/data/`.
- Privacy: Karim never receives routine traffic and never gets private Drive links — only Telegram PDF/photo attachments on explicit handoff (`[📩 Pasar a Karim]`) or urgent escalation.
- Never auto-send emails without Veruska's explicit `[📤 Enviar email]` tap; never delete anything in Gmail.
- Target Google account: `votre-compte@gmail.com`; OAuth scopes strictly `gmail.modify`, `drive.file`, `calendar.events` (no Google Contacts scope).
- Home Assistant todo entity default: `todo.cosas_que_hacer_urgente`, syncing `high`/`critical` `action_needed` tasks bidirectionally.

## Review Focus

1. **Malformed Gemini JSON / non-ISO dates on blurry Catalan scans** -> `ai_engine.py` coerces invalid dates to `None` and raises a typed `AIAnalysisError` on unparseable output without crashing the poller (tested in Task 6).
2. **Expired Google OAuth refresh token (`invalid_grant`) or sustained API failure (>30 min)** -> `google_auth.py` and `scheduler.py` keep the process alive and send Karim a single deduplicated French watchdog alert (tested in Tasks 3 & 8).
3. **Add-on restart mid-cycle / duplicate Gmail poll** -> `db.py` and `scheduler.py` enforce `UNIQUE(gmail_message_id)` and persist reminder stages, `calendar_event_id`, and `escalated_to_karim_at` so restarts never double-archive, double-remind, or double-escalate (tested in Tasks 2 & 8).
4. **Telegram `callback_data` > 64 bytes or stale button taps after task completion / Karim takeover** -> `telegram_bot.py` uses compact `verb:id` callbacks and answers stale taps politely in Spanish without mutating closed tasks or re-escalating (tested in Task 10).
5. **Inline signature images (< 15 KB) & Catalan diacritics/apostrophes/slashes in attachment filenames** -> `gmail_service.py` filters signature images < 15 KB and `drive_archiver.py` sanitizes filenames safely into `YYYY-MM-DD_<Emisor>_<TitreCourt>.<ext>` (tested in Tasks 4 & 5).

---

## File Structure

- `pyproject.toml`, `.gitignore`, `.env.example` — project metadata, Python 3.12 deps, test config.
- `src/veruska_bot/config.py` — typed `Settings` loader (`/data/options.json` with `.env` fallback).
- `src/veruska_bot/models.py` — Pydantic models (`DriveCategory`, `EmailClassification`, `Urgency`, `TriageResult`, `ReplyDraftResult`, `ChatIntentResult`, `EmailMessage`, `Attachment`).
- `src/veruska_bot/db.py` — `Database` (`aiosqlite` + FTS5) for `processed_emails`, `documents`, `tasks`, `draft_replies`, `conversation_history`, `system_state`.
- `src/veruska_bot/google_auth.py` & `scripts/authorize_google.py` — OAuth credential loading, refresh, error typing, one-time interactive Mac authorization script.
- `src/veruska_bot/calendar_sync.py` — `CalendarSync` creating deduplicated Google Calendar events with 24h & 2h reminders.
- `src/veruska_bot/drive_archiver.py` — `DriveArchiver` managing the 10-folder `Administración Veruska/<Category>/<YYYY>/` tree, PDF archival summaries (`fpdf2`), filename sanitization, and file download.
- `src/veruska_bot/gmail_service.py` — `GmailService` polling `INBOX` (`Primary`+`Updates` + Promotions/Social keyword pre-filter) and `TRASH` (48h window), label management (`AdminBot/*`), Trash rescue to Archives, thread reply / draft / new email sending, known-sender lookup.
- `src/veruska_bot/ai_engine.py` — `AIEngine` (`google-genai`, `gemini-2.5-flash`) with 4 pipelines: email triage, paper photo/PDF OCR, conversational/voice intent + answer, formal Catalan/Spanish reply composer.
- `src/veruska_bot/ha_bridge.py` — `HomeAssistantBridge` (`httpx` async) for Supervisor/standalone REST API, bidirectional `todo.cosas_que_hacer_urgente` sync, and optional daytime-only Alexa critical alert.
- `src/veruska_bot/scheduler.py` — `SchedulerEngine` handling `Europe/Madrid` quiet hours (`09:00–20:30`), 6h daytime grace window, J-7/J-3/J-1/J0/overdue reminders, Karim escalation rules (including snooze bypass when ≤48h and 48h undated urgent timeout), Sunday 19:00 digests, and >30 min health watchdog.
- `src/veruska_bot/orchestrator.py` — `AdminOrchestrator` coordinating end-to-end email (INBOX & TRASH classification branching) and paper photo/PDF ingestion across AI, Drive, Calendar, DB, HA, and Telegram callbacks.
- `src/veruska_bot/telegram_bot.py` & `src/veruska_bot/main.py` — `TelegramApp` (`python-telegram-bot` v21+ long-polling), strict allowlist, Spanish Veruska UX, French Karim safety-net UX, and async application bootstrap.
- `addon/config.yaml`, `addon/Dockerfile`, `addon/run.sh`, `addon/README.md`, `scripts/deploy_to_ha.sh`, `docs/SETUP_GUIDE.md` — Home Assistant Local Add-on packaging & French setup guide.

---

### Task 1: Project Scaffolding, Typed Config & Domain Models

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `.env.example`
- Create: `src/veruska_bot/__init__.py`
- Create: `src/veruska_bot/config.py`
- Create: `src/veruska_bot/models.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: none.
- Produces:
  - `Settings` (Pydantic BaseModel) and `load_settings(options_path: Path | None = None, env_file: Path | None = None) -> Settings` in `src/veruska_bot/config.py`
  - `DRIVE_CATEGORIES: tuple[str, ...]` (the exact 10 folder names from spec §5.3), `EmailClassification` (`ignore | phishing_warning | info_archive_only | action_needed | appointment`), `Urgency` (`low | medium | high | critical`), `CalendarEventData`, `TriageResult`, `ReplyDraftResult`, `ChatIntentResult`, `Attachment`, `EmailMessage` in `src/veruska_bot/models.py`

- [ ] **Step 1: Initialize repository and Python 3.12 project scaffolding**

Create `pyproject.toml` (`requires-python = ">=3.12"`, runtime deps listed in Tech Stack, dev deps `pytest`, `pytest-asyncio`, `ruff`, `pytest.ini_options` with `asyncio_mode = "auto"` and `pythonpath = ["src"]`), `.gitignore` (ignoring `.venv/`, `.env`, `google_token.json`, `credentials.json`, `*.db`, `__pycache__/`), `.env.example`, and empty `src/veruska_bot/__init__.py`. Run `git init` and `uv sync --python 3.12`.

- [ ] **Step 2: Write failing tests for config loading and model validation**

```python
# tests/test_config.py
import json
from pathlib import Path
from veruska_bot.config import load_settings
from veruska_bot.models import DRIVE_CATEGORIES, TriageResult


def test_load_settings_from_ha_options_json(tmp_path: Path, monkeypatch):
    options = tmp_path / "options.json"
    options.write_text(json.dumps({
        "telegram_bot_token": "tg-token",
        "veruska_telegram_id": 111111,
        "karim_telegram_id": 222222,
        "gemini_api_key": "gem-key",
        "gemini_model": "gemini-2.5-flash",
        "ha_todo_entity": "todo.cosas_que_hacer_urgente",
        "enable_alexa_alerts": False,
        "karim_weekly_digest": True,
    }))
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


def test_triage_result_coerces_invalid_due_date_and_categories():
    assert len(DRIVE_CATEGORIES) == 10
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
```

- [ ] **Step 3: Run test to verify it fails**

Run: `uv run pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'veruska_bot.config'`

- [ ] **Step 4: Implement `src/veruska_bot/config.py` and `src/veruska_bot/models.py`**

- In `config.py`: `load_settings(...)` reads `/data/options.json` if present (or `options_path`), overlays environment variables (`.env` fallback), auto-detects `SUPERVISOR_TOKEN` -> `http://supervisor/core/api` (else `HA_URL` + `HA_TOKEN`), sets `data_dir` default `/data` (or local `./data` when `/data` is absent), and exposes `is_authorized_user(chat_id: int) -> bool`.
- In `models.py`: define `DRIVE_CATEGORIES` (all 10 exact names from spec §5.3), `EmailClassification`, `Urgency`, `CalendarEventData`, `TriageResult` (with Pydantic `@field_validator("due_date", mode="before")` accepting `YYYY-MM-DD` and coercing malformed strings to `None`; unknown `category` falls back to `"10_Otros_Documentos"`), `ReplyDraftResult`, `ChatIntentResult`, `Attachment`, and `EmailMessage`.

- [ ] **Step 5: Run tests and commit**

Run: `uv run pytest tests/test_config.py -v`
Expected: PASS

```bash
git add pyproject.toml .gitignore .env.example src/veruska_bot/__init__.py src/veruska_bot/config.py src/veruska_bot/models.py tests/test_config.py docs/superpowers/
git commit -m "feat: scaffold project, typed config loader, and core domain models"
```

---

### Task 2: Async SQLite + FTS5 Persistence Layer

**Files:**
- Create: `src/veruska_bot/db.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Consumes: `TriageResult` from `veruska_bot.models`.
- Produces: `Database(db_path: Path)` with async methods:
  - `connect() -> None`, `close() -> None`
  - `is_email_processed(gmail_message_id: str) -> bool`
  - `record_processed_email(gmail_message_id: str, thread_id: str, source_box: str, sender: str, subject: str, classification: str, urgency: str, summary_es: str, document_id: int | None) -> bool` (returns `False` on duplicate `gmail_message_id`)
  - `create_document(source: str, category: str, title: str, sender_org: str, doc_date: str | None, amount: float | None, currency: str | None, due_date: str | None, iban_or_ref: str | None, drive_file_id: str | None, drive_link: str | None, summary_es: str, searchable_text: str, gmail_thread_id: str | None = None, gmail_message_id: str | None = None, contact_email: str | None = None) -> int`
  - `get_document(document_id: int) -> dict | None`
  - `search_documents(query: str, limit: int = 5) -> list[dict]` (FTS5 match with safe token quoting + fallback `LIKE`)
  - `find_known_sender_email(org_query: str) -> str | None`
  - `create_task(document_id: int | None, title_es: str, description_es: str, category: str, urgency: str, amount: float | None, currency: str | None, due_date: str | None, grace_until: str | None = None, ha_todo_uid: str | None = None, calendar_event_id: str | None = None, created_at: str | None = None) -> int`
  - `get_task(task_id: int) -> dict | None`
  - `list_active_tasks() -> list[dict]` (`status IN ('pending', 'snoozed')`)
  - `update_task_status(task_id: int, status: str, snooze_until: str | None = None) -> None`
  - `set_task_ha_uid(task_id: int, ha_todo_uid: str) -> None`
  - `set_task_calendar_event_id(task_id: int, calendar_event_id: str) -> None`
  - `has_calendar_event_for_source(source_key: str) -> bool` and `record_calendar_event(source_key: str, event_id: str) -> None`
  - `mark_reminder_stage_sent(task_id: int, stage: str) -> bool` (idempotent; returns `False` if already sent)
  - `mark_task_escalated(task_id: int, escalated_at_iso: str) -> None`
  - `create_draft_reply(...) -> int`, `get_draft_reply(draft_id: int) -> dict | None`, `update_draft_status(draft_id: int, status: str) -> None`, `update_draft_body(draft_id: int, body_formal: str, summary_es: str) -> None`
  - `append_conversation(user_id: int, role: str, content: str, max_history: int = 12) -> None`, `get_conversation(user_id: int, limit: int = 12) -> list[dict]`
  - `get_state(key: str) -> str | None`, `set_state(key: str, value: str) -> None`
  - `get_weekly_stats(since_iso: str) -> dict` (archived count, pending tasks, upcoming appointments)

- [ ] **Step 1: Write failing tests for SQLite schema, FTS5 search, idempotency, and rolling conversation history**

```python
# tests/test_db.py
from pathlib import Path
from veruska_bot.db import Database


async def test_email_deduplication_and_reminder_idempotency(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        assert await db.record_processed_email("msg-1", "thr-1", "inbox", "a@b.es", "IBI", "action_needed", "high", "Resumen", None) is True
        assert await db.record_processed_email("msg-1", "thr-1", "inbox", "a@b.es", "IBI", "action_needed", "high", "Resumen", None) is False
        task_id = await db.create_task(None, "Pagar IBI", "Detalle", "03_Ayuntamiento_y_Generalitat", "high", 210.0, "EUR", "2027-01-10")
        assert await db.mark_reminder_stage_sent(task_id, "D-3") is True
        assert await db.mark_reminder_stage_sent(task_id, "D-3") is False
    finally:
        await db.close()


async def test_fts5_document_search_and_rolling_history(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        doc_id = await db.create_document(
            source="email", category="01_Salud_y_Seguros", title="Póliza Adeslas 2026",
            sender_org="Adeslas", doc_date="2026-12-20", amount=85.0, currency="EUR",
            due_date=None, iban_or_ref=None, drive_file_id="drv-123", drive_link="https://drive/123",
            summary_es="Seguro médico anual", searchable_text="Adeslas seguro salud poliza dental",
            contact_email="clientes@adeslas.es",
        )
        hits = await db.search_documents("seguro adeslas?")
        assert len(hits) == 1 and hits[0]["id"] == doc_id
        assert await db.find_known_sender_email("Adeslas") == "clientes@adeslas.es"

        for i in range(15):
            await db.append_conversation(111, "user", f"msg-{i}", max_history=12)
        hist = await db.get_conversation(111, limit=12)
        assert len(hist) == 12
        assert hist[0]["content"] == "msg-3"
    finally:
        await db.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_db.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'veruska_bot.db'`

- [ ] **Step 3: Implement `Database` in `src/veruska_bot/db.py`**

Create WAL-mode SQLite schema with `processed_emails` (`gmail_message_id TEXT UNIQUE`), `documents`, `documents_fts` (FTS5 synced via triggers or explicit insert), `tasks` (including `grace_until`, `reminded_stages` JSON list, `ha_todo_uid`, `calendar_event_id`, `escalated_to_karim_at`), `calendar_dedup`, `draft_replies`, `conversation_history`, and `system_state`. Strip FTS5 special punctuation (`?`, `*`, `"`, `:`) when building FTS queries so Catalan/Spanish punctuation never throws `OperationalError`.

- [ ] **Step 4: Run tests and commit**

Run: `uv run pytest tests/test_db.py -v`
Expected: PASS

```bash
git add src/veruska_bot/db.py tests/test_db.py
git commit -m "feat: add async SQLite persistence with FTS5 search and idempotent tracking"
```

---

### Task 3: Google OAuth Helper & Google Calendar Sync

**Files:**
- Create: `src/veruska_bot/google_auth.py`
- Create: `src/veruska_bot/calendar_sync.py`
- Create: `scripts/authorize_google.py`
- Test: `tests/test_google_auth_and_calendar.py`

**Interfaces:**
- Consumes: `Database` (`has_calendar_event_for_source`, `record_calendar_event`), `CalendarEventData`.
- Produces:
  - `GOOGLE_SCOPES: tuple[str, ...]` (`gmail.modify`, `drive.file`, `calendar.events`), `GoogleAuthError`, `GoogleAuthManager(token_path: Path)` with `get_credentials() -> Credentials` (auto-refreshes & persists updated token; raises `GoogleAuthError` on missing file or `RefreshError`/`invalid_grant`)
  - `CalendarSync(calendar_client, db: Database, timezone: str = "Europe/Madrid")` with `async def create_event_if_new(source_key: str, event: CalendarEventData) -> str | None`

- [ ] **Step 1: Write failing tests for OAuth refresh failure and Calendar deduplication**

```python
# tests/test_google_auth_and_calendar.py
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
    monkeypatch.setattr("veruska_bot.google_auth.Credentials.from_authorized_user_file", lambda *a, **kw: fake_creds)
    mgr = GoogleAuthManager(token_file)
    with pytest.raises(GoogleAuthError, match="invalid_grant"):
        mgr.get_credentials()


async def test_calendar_sync_creates_once_with_reminders(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        client = MagicMock()
        client.events.return_value.insert.return_value.execute.return_value = {"id": "evt-42"}
        sync = CalendarSync(client, db)
        ev = CalendarEventData(title="Cita CatSalut", start_iso="2027-01-12T10:00:00+01:00", end_iso="2027-01-12T10:30:00+01:00", location="CAP Raval")
        first = await sync.create_event_if_new("email:msg-9", ev)
        second = await sync.create_event_if_new("email:msg-9", ev)
        assert first == "evt-42"
        assert second is None
        assert client.events.return_value.insert.call_count == 1
        body = client.events.return_value.insert.call_args.kwargs["body"]
        assert body["reminders"]["overrides"] == [{"method": "popup", "minutes": 1440}, {"method": "popup", "minutes": 120}]
    finally:
        await db.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_google_auth_and_calendar.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `google_auth.py`, `calendar_sync.py`, and `scripts/authorize_google.py`**

- `google_auth.py`: wraps `google.oauth2.credentials.Credentials.from_authorized_user_file`, refreshes with `google.auth.transport.requests.Request()`, writes refreshed token back atomically, raises `GoogleAuthError` on `RefreshError` or missing token.
- `calendar_sync.py`: runs blocking Google client insert in `asyncio.to_thread`, adds 24h (`1440`) and 2h (`120`) popup reminders, defaults `end_iso` to `start_iso + 1h` if missing, persists `source_key -> event_id` in `db`.
- `scripts/authorize_google.py`: CLI script using `InstalledAppFlow.from_client_secrets_file(credentials_path, GOOGLE_SCOPES)` with `access_type="offline"`, `prompt="consent"` to save `google_token.json` for `votre-compte@gmail.com`.

- [ ] **Step 4: Run tests and commit**

Run: `uv run pytest tests/test_google_auth_and_calendar.py -v`
Expected: PASS

```bash
git add src/veruska_bot/google_auth.py src/veruska_bot/calendar_sync.py scripts/authorize_google.py tests/test_google_auth_and_calendar.py
git commit -m "feat: add Google OAuth manager, authorization script, and deduplicated Calendar sync"
```

---

### Task 4: Google Drive Archiver

**Files:**
- Create: `src/veruska_bot/drive_archiver.py`
- Test: `tests/test_drive_archiver.py`

**Interfaces:**
- Consumes: `DRIVE_CATEGORIES` from `veruska_bot.models`.
- Produces:
  - `sanitize_filename_part(text: str, max_len: int = 40) -> str`
  - `build_archive_filename(doc_date: str, sender_org: str, title: str, ext: str) -> str`
  - `render_summary_pdf(title: str, sender_org: str, doc_date: str, summary_es: str, original_text: str) -> bytes`
  - `DriveArchiver(drive_client, root_folder_name: str = "Administración Veruska")` with:
    - `async def ensure_folder_path(category: str, year: str) -> str` (caches folder IDs in memory)
    - `async def upload_bytes(category: str, year: str, filename: str, content: bytes, mime_type: str) -> tuple[str, str]` (`(file_id, web_view_link)`)
    - `async def download_bytes(file_id: str) -> tuple[bytes, str, str]` (`(content, filename, mime_type)`)

- [ ] **Step 1: Write failing tests for filename sanitization, folder hierarchy caching, PDF summary generation, and upload/download**

```python
# tests/test_drive_archiver.py
from unittest.mock import MagicMock
from veruska_bot.drive_archiver import DriveArchiver, build_archive_filename, render_summary_pdf


def test_catalan_filename_sanitization_and_pdf_generation():
    name = build_archive_filename("2026-12-27", "Ajuntament d'Òrrius / IBI", "Facturació: aigua & llum", ".pdf")
    assert name.startswith("2026-12-27_")
    assert "/" not in name and "'" not in name and ":" not in name
    assert name.endswith(".pdf")
    pdf_bytes = render_summary_pdf("Factura IBI", "Ajuntament de Barcelona", "2026-12-27", "Resumen en español", "Text original en català: pagament obligatori")
    assert pdf_bytes.startswith(b"%PDF")


async def test_drive_archiver_creates_root_category_year_and_caches():
    client = MagicMock()
    client.files.return_value.list.return_value.execute.return_value = {"files": []}
    ids = iter(["root-id", "cat-id", "yr-id"])
    client.files.return_value.create.return_value.execute.side_effect = lambda: {"id": next(ids)}

    archiver = DriveArchiver(client)
    f1 = await archiver.ensure_folder_path("03_Ayuntamiento_y_Generalitat", "2026")
    f2 = await archiver.ensure_folder_path("03_Ayuntamiento_y_Generalitat", "2026")
    assert f1 == "yr-id" and f2 == "yr-id"
    assert client.files.return_value.create.call_count == 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_drive_archiver.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/veruska_bot/drive_archiver.py`**

- `sanitize_filename_part`: normalize with `unicodedata.normalize("NFKD", ...)`, strip diacritics, replace non-alphanumeric chars with `_`, collapse underscores, truncate to `max_len`.
- `render_summary_pdf`: generate a clean lightweight PDF using `fpdf2` (with latin-1/UTF-8 safe fallback encoding so Catalan/Spanish accents never raise `FPDFUnicodeEncodingException`).
- `DriveArchiver`: searches/creates `Administración Veruska` -> `<category>` -> `<year>` using `asyncio.to_thread`, uploads via `MediaIoBaseUpload`, downloads via `get_media` + `files().get(fields="name,mimeType")`.

- [ ] **Step 4: Run tests and commit**

Run: `uv run pytest tests/test_drive_archiver.py -v`
Expected: PASS

```bash
git add src/veruska_bot/drive_archiver.py tests/test_drive_archiver.py
git commit -m "feat: add Google Drive archiver with Catalan-safe filenames and summary PDFs"
```

---

### Task 5: Gmail Watcher, Pre-Filter, Trash Recovery & Reply Sender

**Files:**
- Create: `src/veruska_bot/gmail_service.py`
- Test: `tests/test_gmail_service.py`

**Interfaces:**
- Consumes: `EmailMessage`, `Attachment` from `veruska_bot.models`.
- Produces:
  - `should_prefilter_skip(label_ids: list[str], subject: str, snippet: str) -> bool` (skips `CATEGORY_PROMOTIONS`/`CATEGORY_SOCIAL` unless billing/renewal/subscription keywords appear in `es`/`ca`/`en`/`fr`)
  - `MIN_INLINE_IMAGE_BYTES = 15_360` (15 KB threshold for signature image filtering)
  - `GmailService(gmail_client)` with:
    - `async def fetch_recent_messages(source_box: str, lookback_days: int) -> list[EmailMessage]` (`source_box` in `"inbox"`, `"trash"`)
    - `async def apply_label(message_id: str, label_name: str) -> None` (creates `AdminBot/*` labels on demand & caches IDs)
    - `async def recover_from_trash_to_archive(message_id: str) -> None` (calls `untrash`, removes `INBOX`, adds `AdminBot/Recuperado`)
    - `async def send_email(to_email: str, subject: str, body: str, thread_id: str | None = None, reply_to_message_id: str | None = None) -> str`
    - `async def create_draft(to_email: str, subject: str, body: str, thread_id: str | None = None) -> str`
    - `async def search_sender_by_query(query: str) -> str | None`

- [ ] **Step 1: Write failing tests for Promotions/Social pre-filtering, <15 KB signature filtering, Trash recovery, and reply sending**

```python
# tests/test_gmail_service.py
import base64
from unittest.mock import MagicMock
from veruska_bot.gmail_service import GmailService, should_prefilter_skip


def test_prefilter_skips_promos_unless_billing_keywords():
    assert should_prefilter_skip(["INBOX", "CATEGORY_PROMOTIONS"], "¡50% en zapatos!", "Solo hoy") is True
    assert should_prefilter_skip(["INBOX", "CATEGORY_PROMOTIONS"], "Renovación automática de tu suscripción", "Se cobrará 12€") is False
    assert should_prefilter_skip(["INBOX", "CATEGORY_UPDATES"], "Cita médica", "Confirmación") is False


async def test_extracts_attachments_ignoring_small_signature_images():
    client = MagicMock()
    small_logo = base64.urlsafe_b64encode(b"x" * 2000).decode()
    real_pdf = base64.urlsafe_b64encode(b"%PDF-1.4" + b"0" * 20000).decode()
    client.users.return_value.messages.return_value.list.return_value.execute.return_value = {"messages": [{"id": "m1"}]}
    client.users.return_value.messages.return_value.get.return_value.execute.return_value = {
        "id": "m1", "threadId": "t1", "labelIds": ["INBOX"], "snippet": "Factura",
        "payload": {
            "headers": [{"name": "From", "value": "Endesa <facturas@endesa.es>"}, {"name": "Subject", "value": "Factura luz"}],
            "parts": [
                {"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(b"Hola factura").decode()}},
                {"mimeType": "image/png", "filename": "logo.png", "body": {"size": 2000, "attachmentId": "att-logo"}},
                {"mimeType": "application/pdf", "filename": "factura.pdf", "body": {"size": 20008, "attachmentId": "att-pdf"}},
            ],
        },
    }
    client.users.return_value.messages.return_value.attachments.return_value.get.return_value.execute.side_effect = [
        {"data": real_pdf},
    ]
    svc = GmailService(client)
    msgs = await svc.fetch_recent_messages("inbox", lookback_days=7)
    assert len(msgs) == 1
    assert [a.filename for a in msgs[0].attachments] == ["factura.pdf"]


async def test_recover_from_trash_moves_to_archive_with_recuperado_label():
    client = MagicMock()
    client.users.return_value.labels.return_value.list.return_value.execute.return_value = {"labels": [{"id": "lbl-rec", "name": "AdminBot/Recuperado"}]}
    svc = GmailService(client)
    await svc.recover_from_trash_to_archive("m-del-1")
    client.users.return_value.messages.return_value.untrash.assert_called_once_with(userId="me", id="m-del-1")
    mod = client.users.return_value.messages.return_value.modify.call_args.kwargs["body"]
    assert "INBOX" in mod["removeLabelIds"] and "lbl-rec" in mod["addLabelIds"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_gmail_service.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/veruska_bot/gmail_service.py`**

Implement recursive MIME payload extraction (plain text + HTML fallback stripped of tags + attachment download skipping `image/*` with `size < 15360`), `is_replyable` detection (`no-reply`, `noreply`, `donotreply` -> `False`), `AdminBot/*` label caching, `recover_from_trash_to_archive`, RFC 2822 `EmailMessage` construction for `send_email` / `create_draft` with `In-Reply-To` / `References` when `thread_id` is supplied, and `search_sender_by_query`.

- [ ] **Step 4: Run tests and commit**

Run: `uv run pytest tests/test_gmail_service.py -v`
Expected: PASS

```bash
git add src/veruska_bot/gmail_service.py tests/test_gmail_service.py
git commit -m "feat: add Gmail polling, promo pre-filter, Trash recovery, and reply sender"
```

---

### Task 6: Gemini Multimodal AI Engine

**Files:**
- Create: `src/veruska_bot/ai_engine.py`
- Test: `tests/test_ai_engine.py`

**Interfaces:**
- Consumes: `EmailMessage`, `TriageResult`, `ReplyDraftResult`, `ChatIntentResult` from `veruska_bot.models`.
- Produces: `AIAnalysisError`, `AIEngine(api_key: str, model: str = "gemini-2.5-flash", client=None)` with:
  - `async def analyze_email(email: EmailMessage) -> TriageResult` (passes text + up to 3 PDF/image attachments <= 10 MB via `types.Part.from_bytes`)
  - `async def analyze_paper_document(file_bytes: bytes, mime_type: str, caption: str = "") -> TriageResult`
  - `async def explain_more(doc_summary: str, original_context: str) -> str` (step-by-step plain Spanish explanation, no jargon)
  - `async def compose_formal_reply(user_intent: str, original_context: str, recipient_language: str, voice_bytes: bytes | None = None) -> ReplyDraftResult`
  - `async def understand_chat_or_voice(text: str | None, voice_bytes: bytes | None, history: list[dict], active_tasks_summary: str) -> ChatIntentResult` (returns intent: `list_pending | search_document | ask_question | draft_reply | general_chat`, `search_query`, `recipient_query`, `reply_es`)
  - `async def translate_alert_for_karim(title_es: str, summary_es: str, action_es: str | None, due_date: str | None, amount: float | None, currency: str | None) -> str` (concise French summary for Karim)

- [ ] **Step 1: Write failing tests for structured Catalan triage, malformed JSON handling, multimodal photo/voice input, and formal reply composition**

```python
# tests/test_ai_engine.py
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import pytest
from veruska_bot.ai_engine import AIAnalysisError, AIEngine
from veruska_bot.models import EmailMessage


def _mock_client(return_text: str):
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text=return_text))
    return client


async def test_analyze_catalan_email_returns_structured_triage():
    payload = (
        '{"classification":"action_needed","detected_language":"ca","sender_org":"Agència Tributària de Catalunya",'
        '"category":"02_Hacienda_e_Impuestos","urgency":"high","title_es":"Pago impuesto catalán",'
        '"summary_es":"Te piden pagar un impuesto autonómico antes del día 15.","action_es":"Pagar con la carta de pago",'
        '"amount":142.5,"currency":"EUR","due_date":"2027-01-15","keywords":["hacienda","impuesto","atc"]}'
    )
    engine = AIEngine(api_key="test", client=_mock_client(payload))
    msg = EmailMessage(message_id="m1", thread_id="t1", source_box="inbox", sender="atc@gencat.cat", subject="Avís de pagament", body_text="Cal abonar 142,50 EUR")
    res = await engine.analyze_email(msg)
    assert res.classification == "action_needed"
    assert res.detected_language == "ca"
    assert res.due_date == "2027-01-15"
    assert res.amount == 142.5


async def test_malformed_gemini_json_raises_typed_ai_analysis_error():
    engine = AIEngine(api_key="test", client=_mock_client("{broken json"))
    with pytest.raises(AIAnalysisError):
        await engine.analyze_paper_document(b"\xff\xd8\xff", "image/jpeg")


async def test_compose_formal_reply_accepts_ogg_voice_note():
    payload = '{"target_language":"ca","subject":"Sol·licitud d\'ajornament","body_formal":"Benvolguts, sol·licito un ajornament fins divendres.","summary_es":"Les pides amablemente pagar el viernes."}'
    client = _mock_client(payload)
    engine = AIEngine(api_key="test", client=client)
    res = await engine.compose_formal_reply("", "Avís de pagament", "ca", voice_bytes=b"OggS-fake")
    assert res.target_language == "ca"
    assert "viernes" in res.summary_es
    assert client.aio.models.generate_content.await_count == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_ai_engine.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/veruska_bot/ai_engine.py`**

Use `from google import genai` and `from google.genai import types`, calling `await self._client.aio.models.generate_content(model=self.model, contents=..., config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=...))` for structured outputs, passing binary photos/PDFs/audio via `types.Part.from_bytes(data=..., mime_type=...)`, and wrapping JSON/Pydantic parsing errors into `AIAnalysisError`. System prompts explicitly enforce Barcelona/Catalonia admin context, warm jargon-free Spanish for Veruska, and automatic scam/phishing + subscription-renewal detection.

- [ ] **Step 4: Run tests and commit**

Run: `uv run pytest tests/test_ai_engine.py -v`
Expected: PASS

```bash
git add src/veruska_bot/ai_engine.py tests/test_ai_engine.py
git commit -m "feat: add Gemini 2.5 Flash multimodal AI engine for Catalan/Spanish triage, OCR, voice, and replies"
```

---

### Task 7: Home Assistant Bridge (Bidirectional `local_todo` + Optional Alexa)

**Files:**
- Create: `src/veruska_bot/ha_bridge.py`
- Test: `tests/test_ha_bridge.py`

**Interfaces:**
- Consumes: `Settings`, `Database`.
- Produces: `HomeAssistantBridge(base_url: str, token: str, todo_entity: str = "todo.cosas_que_hacer_urgente", alexa_notify_service: str | None = None, enable_alexa: bool = False, http_client: httpx.AsyncClient | None = None)` with:
  - `async def add_urgent_todo(summary: str, due_date: str | None = None) -> str | None` (calls `POST /services/todo/add_item`, then fetches items to return `uid` or `summary` handle)
  - `async def complete_todo(item_identifier: str) -> bool` (calls `POST /services/todo/update_item` with `status: "completed"`)
  - `async def fetch_completed_item_identifiers() -> set[str]` (calls `POST /services/todo/get_items?return_response` and collects `uid` + `summary` of items where `status == "completed"`)
  - `async def sync_completions_from_ha(db: Database) -> list[int]` (marks matching active DB tasks as `done` and returns their `task_id`s)
  - `async def send_alexa_alert(message_es: str) -> bool` (no-op returning `False` unless `enable_alexa=True` and `alexa_notify_service` configured)

- [ ] **Step 1: Write failing tests for adding/completing HA todo items, bidirectional completion sync, and Alexa gating**

```python
# tests/test_ha_bridge.py
from pathlib import Path
import httpx
from veruska_bot.db import Database
from veruska_bot.ha_bridge import HomeAssistantBridge


async def test_bidirectional_todo_sync_marks_task_done(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        tid = await db.create_task(None, "Pagar IBI", "Detalle", "03_Ayuntamiento_y_Generalitat", "high", 120.0, "EUR", "2027-01-10", ha_todo_uid="uid-ibi-1")

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/services/todo/get_items"):
                return httpx.Response(200, json={
                    "service_response": {
                        "todo.cosas_que_hacer_urgente": {
                            "items": [{"uid": "uid-ibi-1", "summary": "Pagar IBI", "status": "completed"}]
                        }
                    }
                })
            return httpx.Response(200, json={})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            ha = HomeAssistantBridge("http://supervisor/core/api", "tok", http_client=client)
            completed_ids = await ha.sync_completions_from_ha(db)
            assert completed_ids == [tid]
            task = await db.get_task(tid)
            assert task["status"] == "done"
    finally:
        await db.close()


async def test_alexa_alert_disabled_by_default():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as client:
        ha = HomeAssistantBridge("http://supervisor/core/api", "tok", enable_alexa=False, http_client=client)
        assert await ha.send_alexa_alert("Aviso urgente") is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_ha_bridge.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/veruska_bot/ha_bridge.py`**

Use `Authorization: Bearer <token>` headers, swallow/log transient HA HTTP errors safely without crashing the bot, support both Supervisor URL and standalone URL, and parse Home Assistant's `return_response` format for `todo/get_items`.

- [ ] **Step 4: Run tests and commit**

Run: `uv run pytest tests/test_ha_bridge.py -v`
Expected: PASS

```bash
git add src/veruska_bot/ha_bridge.py tests/test_ha_bridge.py
git commit -m "feat: add Home Assistant bridge with bidirectional todo sync and optional Alexa alerts"
```

---

### Task 8: Scheduler, Quiet Hours, Grace Window, Escalation & Health Watchdog

**Files:**
- Create: `src/veruska_bot/scheduler.py`
- Test: `tests/test_scheduler.py`

**Interfaces:**
- Consumes: `Database`, `HomeAssistantBridge` (`sync_completions_from_ha`, `send_alexa_alert`).
- Produces:
  - `is_within_quiet_daytime(now: datetime) -> bool` (`09:00 <= local_time <= 20:30` in `Europe/Madrid`)
  - `compute_daytime_grace_until(created_at: datetime, grace_hours: int = 6) -> datetime` (counts 6 hours strictly within `09:00–20:30 Europe/Madrid`)
  - `SchedulerEngine(db: Database, ha_bridge: HomeAssistantBridge | None, notify_veruska, notify_karim, send_veruska_digest, send_karim_digest, karim_weekly_digest: bool = True, timezone: str = "Europe/Madrid")` with:
    - `async def run_reminder_and_escalation_tick(now: datetime) -> dict` (first syncs HA completions; respects quiet hours; fires J-7, J-3, J-1, J0, overdue reminders for `pending` tasks & snooze wakeups; enforces Karim escalation rules: ≤48h due `high`/`critical` even if snoozed after `grace_until`, and ≥48h undated `high`/`critical`; optional Alexa on `critical` J0)
    - `async def run_weekly_digest_if_due(now: datetime) -> bool` (Sunday >= 19:00 `Europe/Madrid`, once per ISO week)
    - `async def report_poll_result(ok: bool, error_detail: str | None, now: datetime, immediate_alert: bool = False) -> bool` (Watchdog: alerts Karim immediately on `GoogleAuthError` or after >30 min of consecutive errors, deduplicated until recovered)

- [ ] **Step 1: Write failing tests for quiet hours, 6h daytime grace window, snooze bypass on urgent escalation, undated 48h escalation, and watchdog**

```python
# tests/test_scheduler.py
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo
from veruska_bot.db import Database
from veruska_bot.scheduler import SchedulerEngine, compute_daytime_grace_until, is_within_quiet_daytime

MAD = ZoneInfo("Europe/Madrid")


def test_daytime_grace_window_pauses_overnight():
    # Created at 19:00 -> 1.5h left until 20:30, remaining 4.5h next morning from 09:00 -> 13:30
    created = datetime(2026, 12, 27, 19, 0, tzinfo=MAD)
    grace_end = compute_daytime_grace_until(created, grace_hours=6)
    assert grace_end == datetime(2026, 12, 28, 13, 30, tzinfo=MAD)
    assert is_within_quiet_daytime(datetime(2026, 12, 27, 23, 0, tzinfo=MAD)) is False


async def test_escalation_respects_grace_then_bypasses_snooze_on_urgent(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        grace = datetime(2026, 12, 28, 15, 0, tzinfo=MAD).isoformat()
        tid = await db.create_task(None, "Factura urgente", "Pagar ya", "06_Facturas_y_Pagos", "high", 90.0, "EUR", "2026-12-29", grace_until=grace)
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
        tid = await db.create_task(None, "Cuenta bloqueada", "Llamar banco", "04_Banco_y_Finanzas", "critical", None, None, None, created_at="2026-12-25T10:00:00+01:00")
        n_kar = AsyncMock()
        sched = SchedulerEngine(db, None, AsyncMock(), n_kar, AsyncMock(), AsyncMock())

        await sched.run_reminder_and_escalation_tick(datetime(2026, 12, 27, 11, 0, tzinfo=MAD))
        assert n_kar.await_count == 1

        # Watchdog: first error starts timer, >30 min triggers single alert
        t0 = datetime(2026, 12, 27, 12, 0, tzinfo=MAD)
        assert await sched.report_poll_result(False, "timeout", t0) is False
        assert await sched.report_poll_result(False, "timeout", datetime(2026, 12, 27, 12, 35, tzinfo=MAD)) is True
        assert await sched.report_poll_result(False, "timeout", datetime(2026, 12, 27, 12, 40, tzinfo=MAD)) is False
    finally:
        await db.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_scheduler.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/veruska_bot/scheduler.py`**

Implement `compute_daytime_grace_until`, `is_within_quiet_daytime`, reminder stage evaluation (`D-7`, `D-3`, `D-1`, `D0`, `OVERDUE`, plus `UNDATED-3D`), escalation logic matching all 3 Karim-approved edge cases, Sunday 19:00 digest deduplicated via `system_state["last_digest_week"]`, and watchdog persisted via `system_state`.

- [ ] **Step 4: Run tests and commit**

Run: `uv run pytest tests/test_scheduler.py -v`
Expected: PASS

```bash
git add src/veruska_bot/scheduler.py src/veruska_bot/db.py tests/test_scheduler.py
git commit -m "feat: add scheduler with quiet hours, 6h grace window, escalation rules, digest, and watchdog"
```

---

### Task 9: End-to-End Email & Paper Mail Orchestrator

**Files:**
- Create: `src/veruska_bot/orchestrator.py`
- Test: `tests/test_orchestrator.py`

**Interfaces:**
- Consumes: `Database`, `GmailService`, `DriveArchiver`, `AIEngine`, `CalendarSync`, `HomeAssistantBridge`, `compute_daytime_grace_until`.
- Produces: `AdminOrchestrator(...)` with:
  - `async def poll_gmail_once(now: datetime) -> dict` (polls `inbox` + `trash`, deduplicates via `db`, handles all 5 classifications cleanly per spec §5.1 & §5.4, archives attachments + summary PDF to Drive, creates Calendar events, syncs `high`/`critical` `action_needed` to HA `todo`, sets `grace_until` when urgent & ≤48h, invokes Telegram notification callback)
  - `async def process_paper_document(file_bytes: bytes, mime_type: str, filename: str, caption: str, now: datetime) -> dict` (OCR + Drive archival + task + Calendar + HA sync, returns structured payload for Veruska card)

- [ ] **Step 1: Write failing tests for INBOX action flow and TRASH branching (phishing ignored, info silently archived, action rescued with gentle alert)**

```python
# tests/test_orchestrator.py
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo
from veruska_bot.db import Database
from veruska_bot.models import EmailMessage, TriageResult
from veruska_bot.orchestrator import AdminOrchestrator

MAD = ZoneInfo("Europe/Madrid")


async def test_trash_branching_phishing_silent_info_silent_action_rescued(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        gmail = MagicMock()
        gmail.fetch_recent_messages = AsyncMock(side_effect=[
            [],  # inbox
            [
                EmailMessage(message_id="tr-phish", thread_id="t1", source_box="trash", sender="fake@correos-x.ru", subject="Paquete", body_text="Click"),
                EmailMessage(message_id="tr-info", thread_id="t2", source_box="trash", sender="agua@agbar.es", subject="Recibo pagado", body_text="Pagado"),
                EmailMessage(message_id="tr-act", thread_id="t3", source_box="trash", sender="atc@gencat.cat", subject="Deute pendent", body_text="Pagar demà"),
            ],
        ])
        gmail.recover_from_trash_to_archive = AsyncMock()
        gmail.apply_label = AsyncMock()

        ai = MagicMock()
        ai.analyze_email = AsyncMock(side_effect=[
            TriageResult(classification="phishing_warning", detected_language="es", sender_org="Fake", category="10_Otros_Documentos", urgency="high", title_es="Estafa", summary_es="Phishing"),
            TriageResult(classification="info_archive_only", detected_language="es", sender_org="Agbar", category="05_Vivienda_y_Suministros", urgency="low", title_es="Recibo agua", summary_es="Ya pagado"),
            TriageResult(classification="action_needed", detected_language="ca", sender_org="ATC", category="02_Hacienda_e_Impuestos", urgency="high", title_es="Impuesto ATC", summary_es="Hay que pagar", action_es="Pagar", due_date="2026-12-28"),
        ])

        drive = MagicMock()
        drive.upload_bytes = AsyncMock(return_value=("drv-1", "https://drive/1"))
        ha = MagicMock()
        ha.add_urgent_todo = AsyncMock(return_value="ha-uid-1")
        notify_veruska = AsyncMock()

        orch = AdminOrchestrator(db=db, gmail=gmail, drive=drive, ai=ai, calendar=None, ha=ha, notify_veruska=notify_veruska, lookback_days=7)
        await orch.poll_gmail_once(datetime(2026, 12, 27, 11, 0, tzinfo=MAD))

        # Phishing left in Trash; info & action rescued from Trash
        recovered_ids = [c.args[0] for c in gmail.recover_from_trash_to_archive.call_args_list]
        assert recovered_ids == ["tr-info", "tr-act"]
        # Only action_needed alerts Veruska immediately (and marked rescued_from_trash=True)
        assert notify_veruska.await_count == 1
        assert notify_veruska.call_args.kwargs["rescued_from_trash"] is True
        # Urgent action synced to HA todo
        assert ha.add_urgent_todo.await_count == 1
    finally:
        await db.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_orchestrator.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/veruska_bot/orchestrator.py`**

Implement `poll_gmail_once` and `process_paper_document`: handle `ignore` (label `AdminBot/Ignorado`, silent), `phishing_warning` (immediate alert if in `inbox`; untouched if already in `trash`), `info_archive_only` (archive PDF+attachments to Drive; if in `trash`, recover to Archive with `AdminBot/Recuperado`; silent until Sunday digest unless `is_subscription_renewal=True`), `action_needed` & `appointment` (archive to Drive, create `documents` + `tasks`, set 6h daytime `grace_until` if `high`/`critical` with `due_date <= 48h`, create Calendar event if `calendar_event` present, sync to HA `todo` if `high`/`critical`, notify Veruska with card + buttons). Continue processing remaining emails if one email raises `AIAnalysisError`.

- [ ] **Step 4: Run tests and commit**

Run: `uv run pytest tests/test_orchestrator.py -v`
Expected: PASS

```bash
git add src/veruska_bot/orchestrator.py tests/test_orchestrator.py
git commit -m "feat: add end-to-end email and paper document orchestrator with Trash rescue rules"
```

---

### Task 10: Telegram Bot UX, Main Entrypoint, HA Local Add-on Packaging & Setup Guide

**Files:**
- Create: `src/veruska_bot/telegram_bot.py`
- Create: `src/veruska_bot/main.py`
- Create: `addon/config.yaml`
- Create: `addon/Dockerfile`
- Create: `addon/run.sh`
- Create: `addon/README.md`
- Create: `scripts/deploy_to_ha.sh`
- Create: `docs/SETUP_GUIDE.md`
- Test: `tests/test_telegram_bot.py`

**Interfaces:**
- Consumes: `Settings`, `Database`, `GmailService`, `DriveArchiver`, `AIEngine`, `HomeAssistantBridge`, `SchedulerEngine`, `AdminOrchestrator`.
- Produces:
  - `TelegramAssistant` with compact `callback_data` format (`done:<id>`, `snooze:<id>`, `explain:<id>`, `reply:<id>`, `karim:<id>`, `send:<draft_id>`, `draft:<draft_id>`, `edit:<draft_id>`, `cancel:<draft_id>`, `k_take:<id>`, `k_remind:<id>`, `k_doc:<doc_id>`, `scam_ign:<id>`)
  - Full Veruska handlers (`/pendientes`, `/buscar`, `/resumen`, `/ayuda`, photo/PDF upload, voice note `.ogg`, free-form Spanish chat, reply flow with explicit `[📤 Enviar email]` confirmation or copy-paste fallback when no email exists)
  - Full Karim handlers (`/status`, `[✅ Je m'en occupe]` notifying Veruska gently + closing HA todo, `[⏰ Relancer Veruska demain]`, `[📄 Voir le document]` sending Telegram PDF/photo attachment directly)
  - Entrypoint `python -m veruska_bot.main` running Telegram long-polling + background Gmail/scheduler/HA loops with clean `SIGTERM` shutdown.

- [ ] **Step 1: Write failing tests for allowlist enforcement, compact callback lengths, stale button taps, Karim takeover, and PDF attachment delivery**

```python
# tests/test_telegram_bot.py
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from veruska_bot.db import Database
from veruska_bot.telegram_bot import TelegramAssistant, build_veruska_task_keyboard


def test_callback_data_stays_well_under_telegram_64_byte_limit():
    kb = build_veruska_task_keyboard(task_id=999999, can_reply=True)
    for row in kb.inline_keyboard:
        for btn in row:
            assert len(btn.callback_data.encode("utf-8")) <= 64


async def test_unauthorized_user_is_silently_ignored(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        assistant = TelegramAssistant(settings=MagicMock(veruska_telegram_id=111, karim_telegram_id=222, is_authorized_user=lambda cid: cid in (111, 222)), db=db, gmail=MagicMock(), drive=MagicMock(), ai=MagicMock(), ha=None, orchestrator=MagicMock())
        update = MagicMock()
        update.effective_user.id = 999999
        update.message.reply_text = AsyncMock()
        await assistant.handle_text(update, MagicMock())
        assert update.message.reply_text.await_count == 0
    finally:
        await db.close()


async def test_stale_done_tap_and_karim_takeover_and_pdf_attachment(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        doc_id = await db.create_document("email", "06_Facturas_y_Pagos", "Factura", "Endesa", "2026-12-27", 80.0, "EUR", "2026-12-29", None, "drv-99", None, "Luz", "Endesa luz")
        tid = await db.create_task(doc_id, "Pagar luz", "80 EUR", "06_Facturas_y_Pagos", "high", 80.0, "EUR", "2026-12-29", ha_todo_uid="ha-1")

        ha = MagicMock(complete_todo=AsyncMock(return_value=True))
        drive = MagicMock(download_bytes=AsyncMock(return_value=(b"%PDF-1.4", "factura.pdf", "application/pdf")))
        bot = MagicMock(send_message=AsyncMock(), send_document=AsyncMock())
        ctx = MagicMock(bot=bot)

        assistant = TelegramAssistant(settings=MagicMock(veruska_telegram_id=111, karim_telegram_id=222, is_authorized_user=lambda cid: cid in (111, 222)), db=db, gmail=MagicMock(), drive=drive, ai=MagicMock(), ha=ha, orchestrator=MagicMock())

        # Karim clicks [Je m'en occupe]
        cb_karim = MagicMock()
        cb_karim.effective_user.id = 222
        cb_karim.callback_query.data = f"k_take:{tid}"
        cb_karim.callback_query.answer = AsyncMock()
        cb_karim.callback_query.edit_message_reply_markup = AsyncMock()
        await assistant.handle_callback(cb_karim, ctx)

        task = await db.get_task(tid)
        assert task["status"] == "handled_by_karim"
        assert ha.complete_todo.await_count == 1
        assert "Karim" in bot.send_message.call_args.kwargs["text"]

        # Stale tap by Veruska on already-handled task replies politely without error
        cb_ver = MagicMock()
        cb_ver.effective_user.id = 111
        cb_ver.callback_query.data = f"done:{tid}"
        cb_ver.callback_query.answer = AsyncMock()
        await assistant.handle_callback(cb_ver, ctx)
        assert "hecha" in cb_ver.callback_query.answer.call_args.args[0].lower() or "encarga" in cb_ver.callback_query.answer.call_args.args[0].lower()

        # Karim clicks [Voir le document] -> receives Telegram attachment, not Drive link
        cb_doc = MagicMock()
        cb_doc.effective_user.id = 222
        cb_doc.callback_query.data = f"k_doc:{doc_id}"
        cb_doc.callback_query.answer = AsyncMock()
        await assistant.handle_callback(cb_doc, ctx)
        assert bot.send_document.await_count == 1
    finally:
        await db.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_telegram_bot.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `telegram_bot.py`, `main.py`, `addon/*`, `scripts/deploy_to_ha.sh`, and `docs/SETUP_GUIDE.md`**

- `telegram_bot.py`: implement all Veruska & Karim handlers, inline keyboards, state tracking for reply drafting / editing, voice note download (`get_file().download_as_bytearray()`), photo/PDF upload handling, FTS5 document retrieval + Drive download -> `send_document`, and clean error handling.
- `main.py`: builds `Settings`, `Database`, `GoogleAuthManager` (with graceful startup even if token refresh fails so Watchdog immediately alerts Karim!), `GmailService`, `DriveArchiver`, `CalendarSync`, `AIEngine`, `HomeAssistantBridge`, `AdminOrchestrator`, `SchedulerEngine`, and `TelegramAssistant`, running Telegram long-polling alongside background tasks (`poll_gmail_once` every 3 min, `run_reminder_and_escalation_tick` every 5 min, `run_weekly_digest_if_due`).
- `addon/config.yaml`: `name: "Assistant Admin Veruska"`, `slug: "veruska_admin_bot"`, `arch: ["aarch64", "amd64"]`, `homeassistant_api: true`, `startup: application`, `options` & `schema` for Telegram token, IDs, Gemini API key/model, HA todo entity, optional Alexa toggle/service, Karim weekly digest toggle.
- `addon/Dockerfile` & `addon/run.sh`: `python:3.12-slim` installing `src/` + `pyproject.toml` from the add-on build context root, running `python -m veruska_bot.main`.
- `scripts/deploy_to_ha.sh`: stages `addon/*`, `pyproject.toml`, and `src/` together into `/addons/veruska_admin_bot` on Home Assistant via SSH/rsync (and optionally copies `google_token.json` into `/addon_configs` or `/data` instructions).
- `docs/SETUP_GUIDE.md`: clear step-by-step French guide (BotFather, Telegram IDs, Google Cloud OAuth Desktop credentials for `votre-compte@gmail.com`, running `scripts/authorize_google.py`, Gemini API key with Google AI Ultra credits, installing & starting the local add-on in Home Assistant).

- [ ] **Step 4: Run full test suite & linter, then commit**

Run: `uv run pytest -v && uv run ruff check src tests`
Expected: All tests PASS, 0 lint errors.

```bash
git add src/veruska_bot/telegram_bot.py src/veruska_bot/main.py addon/ scripts/deploy_to_ha.sh docs/SETUP_GUIDE.md tests/test_telegram_bot.py
git commit -m "feat: add Telegram bot UX, entrypoint, HA local add-on packaging, and setup guide"
```
