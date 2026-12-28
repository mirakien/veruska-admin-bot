# Assistant Admin Veruska v0.2.0 Super-Upgrade Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (chosen by Karim).

**Goal:** Implement all 8 v0.2.0 upgrades (Gemini TTS Spanish audio, 1-tap HTML IBAN copy & `/pendientes` buttons, Barcelona/Spain bureaucracy guide + eve prep reminders, `00_Documentos_Importantes` expiry vault with 60/30/7-day alerts, Karim `/scan <days>` silent backfill, native Drive Google Sheet + 3 HA dashboard sensors, and 09:30 Morning Brief on active days) cleanly with full TDD and zero new OAuth scopes.

**Spec:** `docs/superpowers/specs/2026-12-28-v020-super-upgrade-design.md`

## Global Constraints
- Keep all 47 existing tests green; bump add-on version to `0.2.0`.
- Zero new Google OAuth scopes (`drive.file` handles native Google Sheet creation/update via CSV conversion).
- Zero `ffmpeg` dependency: Gemini 3.8 Flash-Lite TTS returns WAV (`v1beta` Interactions API) sent via Telegram `send_audio`.
- Escape ALL dynamic text with `html.escape` whenever `parse_mode="HTML"` is used so `<`, `>`, `&` in emails never break Telegram rendering.
- Respect `Europe/Madrid` quiet hours (`09:00–20:30`) and strict allowlist (`VERUSKA_TELEGRAM_ID`, `KARIM_TELEGRAM_ID`).

## Review Focus
1. **Telegram HTML injection / broken tags** from `<` or `&` in email senders/subjects/IBANs -> escape everything with `html.escape` before wrapping `<code>` / `<b>` (tested in Task 6).
2. **Gemini TTS failure or empty audio** -> catch cleanly and fall back to text without breaking card or voice handling (tested in Task 3 & 6).
3. **`/scan` abuse or Veruska calling `/scan`** -> strictly Karim-only, clamped to `1..90` days, never sends per-email notifications to Veruska, and prevents concurrent overlapping scans (tested in Task 5 & 6).
4. **Google Sheet update failure or missing `finance_sheet_file_id`** -> best-effort sync that logs warning and never blocks email archiving or task completion (tested in Task 4).
5. **Morning Brief firing on calm days or firing twice after restart** -> returns `False` when zero today/overdue items, deduplicated via `system_state["last_morning_brief_date"]` (tested in Task 5).

---

### Task 1: Vault Category, Config Flags & Barcelona Bureaucracy Guide
- **Files:** `veruska_admin_bot/src/veruska_bot/models.py`, `config.py`, `barcelona_guide.py`, `veruska_admin_bot/config.yaml`, `tests/test_v020_guide_and_models.py`
- Add `00_Documentos_Importantes` to `DRIVE_CATEGORIES`, `expiry_date: str | None = None` (ISO-validated) to `TriageResult`, `enable_voice_replies: bool = True` and `enable_morning_brief: bool = True` to `Settings` and `config.yaml` (`0.2.0`).
- Create `barcelona_guide.py` with `lookup_barcelona_guide(sender_org: str, text: str) -> BureaucracyGuide | None` returning official URL + short Spanish document checklist for Ajuntament, Generalitat, CatSalut, ATC, AEAT/Hacienda, Seguridad Social, Extranjería.

### Task 2: SQLite Schema Upgrades for Expiries, Finance Rows & Morning Items
- **Files:** `veruska_admin_bot/src/veruska_bot/db.py`, `tests/test_v020_db.py`
- Idempotent `ALTER TABLE` + schema columns: `documents.expiry_date`, `documents.expiry_reminded_stages`, `tasks.task_kind` (`action` | `appointment` | `prep_reminder`).
- Methods: `list_expiring_documents()`, `has_expiry_stage_sent(doc_id, stage)`, `mark_expiry_stage_sent(doc_id, stage)`, `list_finance_rows()`, `get_morning_brief_items(today_iso: str)`.

### Task 3: Gemini 3.8 Flash-Lite TTS Audio Synthesis & Expiry Extraction
- **Files:** `veruska_admin_bot/src/veruska_bot/ai_engine.py`, `tests/test_v020_tts.py`
- Update `_TRIAGE_SYSTEM_PROMPT` to extract `expiry_date` and classify NIE/passport/TSI/leases/policies/warranties into `00_Documentos_Importantes`.
- Add `synthesize_speech_es(text: str) -> bytes` calling `v1beta` Interactions API (`gemini-3.8-flash-lite-tts`, `voice="Kore"`, `response_format={"type": "audio"}`) via `asyncio.to_thread` and decoding `interaction.output_audio.data`; raise `AIAnalysisError` on failure.

### Task 4: Native Drive Google Sheet Tracker & Home Assistant Dashboard Sensors
- **Files:** `veruska_admin_bot/src/veruska_bot/drive_archiver.py`, `ha_bridge.py`, `tests/test_v020_dashboard.py`
- `DriveArchiver.sync_finance_sheet(rows: list[dict], existing_file_id: str | None = None) -> tuple[str, str]` uploading UTF-8 BOM CSV converted to native `application/vnd.google-apps.spreadsheet` (`Control_Facturas_Veruska`), updating in place when `existing_file_id` exists.
- `HomeAssistantBridge.publish_dashboard_sensors(active_tasks: list[dict]) -> bool` pushing `sensor.veruska_factures_en_attente`, `sensor.veruska_total_a_payer_eur`, and `sensor.veruska_prochaine_echeance` via `POST /states/<entity_id>`.

### Task 5: Scheduler Morning Brief, 60/30/7-Day Expiry Alerts & Orchestrator Silent Backfill + Eve Prep
- **Files:** `veruska_admin_bot/src/veruska_bot/scheduler.py`, `orchestrator.py`, `tests/test_v020_scheduler_and_backfill.py`
- `SchedulerEngine.run_morning_brief_if_due(now)` (09:30–11:30 `Europe/Madrid`, only when today/overdue items exist, deduplicated per day).
- `SchedulerEngine.run_expiry_alerts(now)` checking `J-60`, `J-30`, `J-7` on `documents.expiry_date` and notifying Veruska (persist after delivery!).
- `AdminOrchestrator.backfill_gmail_silently(lookback_days: int, now: datetime) -> dict` (clamped `1..90`, `max_results=200`, archives silently, creates tasks/expiries/Calendar, refreshes finance Sheet + HA sensors, never spams Veruska).
- Auto-create `prep_reminder` task the day before any detected `appointment` (with Barcelona checklist if applicable) and refresh HA sensors + Drive Sheet after changes.

### Task 6: Telegram UX Upgrades (HTML 1-Tap IBAN, `[🔊 Escuchar]`, `/pendientes` Buttons, `/scan`, Voice Replies) & Wiring
- **Files:** `veruska_admin_bot/src/veruska_bot/telegram_bot.py`, `main.py`, `tests/test_v020_telegram_ux.py`
- HTML-escaped `format_veruska_card` with `<code>IBAN</code>` 1-tap copy + Barcelona official link & checklist block.
- `[🔊 Escuchar]` (`tts:<task_id>`) button on task cards + automatic audio companion reply on voice messages when `enable_voice_replies=True`.
- `/pendientes` sends individual visual cards with `[✅ Ya está hecho]`, `[🔊 Escuchar]`, `[📩 Pasar a Karim]` + 1-tap `<code>IBAN</code>`.
- `/scan <jours>` Karim-only command triggering `backfill_gmail_silently` with lock guard + clean French summary.
- Wire morning brief, expiry alerts, HA sensors, and Sheet sync in `main.py`.
