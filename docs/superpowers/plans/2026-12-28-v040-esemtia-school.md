# Esemtia School Module (v0.4.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (inline TDD + final independent `pro` review).

**Goal:** Add complete Esemtia school tracking (`/notas`, `/colegio`, automatic bulletin & Esemtia email extraction, discreet Karim alerts for absences/failing grades, and optional iCal feed sync).

**Architecture:** Extend SQLite (`school_grades`, `school_events`), `TriageResult` (typed `SchoolGradeEntry`/`SchoolEventEntry`), `AdminOrchestrator`, `TelegramAssistant`, `Settings`/`config.yaml`, plus a standalone dependency-free `esemtia_ical.py` module.

**Tech Stack:** Python 3.12, `pydantic`, `aiosqlite`, `httpx`, `python-telegram-bot`, `pytest`, `ruff`.

**Spec:** `docs/superpowers/specs/2026-12-28-v040-esemtia-school-design.md`

## Global Constraints
- Zero new PyPI dependencies; zero new OAuth scopes.
- Strict Gemini `response_schema` compatibility (no `dict` / `additionalProperties` in `TriageResult`).
- No private school URLs or credentials committed to GitHub.
- Strict RED → GREEN TDD + full suite + `ruff check` + independent `pro` review.

## Review Focus
1. **Catalan grade scales (`NA`, `AS`, `AN`, `AE`) vs numeric (`0–10`):** Below-average detection must handle BOTH numeric `< 5.0` and Catalan/Spanish qualitative grades (`NA`, `No assolit`, `Insuficient`, `Suspenso`), while NOT falsely flagging `7.5` or `AS` (`Assolit`) or `AN` (`Assolit Notable`).
2. **Duplicate report-card uploads & `/scan` noise:** Uploading the same trimester bulletin twice must update existing `(subject, term)` rows rather than double-listing subjects, and silent `/scan` must NOT spam Karim with old absences/grades.
3. **Malformed/huge/private iCal feeds:** `esemtia_ical.py` must reject non-`http(s)` schemes (SSRF hygiene: reject `file://`, `ftp://`, loopback/private IPs? wait — reject non-http/https schemes and cap response at 2 MB, handle invalid UTF-8 / malformed `DTSTART` gracefully without crashing `scheduler_loop`).
4. **HTML escaping in `/notas` & `/colegio`:** Teacher comments or iCal summaries containing `<`, `>`, `&` must be safely HTML-escaped so Telegram never rejects messages with `400 Bad Request`.
5. **Karim alert error isolation:** If sending a school alert to Karim fails, email/bulletin archiving and Veruska's Telegram card must still succeed cleanly.

---

### Task 1: School Grades & Events Models and SQLite Persistence
**Files:** `veruska_admin_bot/src/veruska_bot/models.py`, `veruska_admin_bot/src/veruska_bot/db.py`, `tests/test_v040_school_db.py`
- `SchoolGradeEntry`, `SchoolEventEntry`, `is_failing_grade(grade_text, grade_numeric) -> bool`
- `Database.upsert_school_grades`, `Database.list_school_grades`, `Database.record_school_event`, `Database.list_upcoming_school_events`, `Database.list_recent_school_events`

### Task 2: Esemtia Triage Prompt, Orchestrator Persistence & Karim School Alerts
**Files:** `veruska_admin_bot/src/veruska_bot/ai_engine.py`, `veruska_admin_bot/src/veruska_bot/orchestrator.py`, `tests/test_v040_esemtia_triage.py`
- Esemtia triage prompt rule for grades/bulletins/absences/exams/homework
- Orchestrator persists `school_grades` & `school_events` on emails + paper/PDF/screenshots, triggers `notify_karim_school` on new absences or below-average grades (skipped during `silent=True`)

### Task 3: Optional Esemtia iCal Feed Sync (`esemtia_ical.py` + `config.py` + `config.yaml` + `main.py`)
**Files:** `veruska_admin_bot/src/veruska_bot/esemtia_ical.py`, `veruska_admin_bot/src/veruska_bot/config.py`, `veruska_admin_bot/config.yaml`, `veruska_admin_bot/src/veruska_bot/main.py`, `tests/test_v040_ical.py`
- RFC 5545 parser (`parse_ical_events`), `sync_esemtia_ical_feed` with scheme validation, 2 MB cap, UID dedup, Calendar sync, and hourly throttle in `scheduler_loop`

### Task 4: Telegram `/notas` & `/colegio` Commands + Karim French School Alert + Docs
**Files:** `veruska_admin_bot/src/veruska_bot/telegram_bot.py`, `veruska_admin_bot/README.md`, `tests/test_v040_telegram_school.py`
- `/notas` (`/notes`, `/boletin`), `/colegio` (`/escola`, `/esemtia`, `/aythana`), `send_karim_school_alert`, updated `/start` help & README
