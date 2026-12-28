# Assistant Admin Veruska v0.3.0 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver v0.3.0 of Assistant Admin Veruska with a local identity vault (`/perfil`), smart Drive attachments in email drafts, 5-business-day sent-email follow-ups, Aythana's Catalan school mode, a Budget Guardian (`/gastos` + hike/trial alerts + monthly HA sensor), and calm privacy-safe Alexa morning announcements.

**Architecture:** All 6 features extend the existing local Python 3.12 async add-on (`SQLite + FTS5`, `GmailService`, `DriveArchiver`, `AIEngine`, `SchedulerEngine`, `HomeAssistantBridge`, `TelegramAssistant`) with idempotent SQLite migrations, zero new OAuth scopes, and strict separation of private profile data on the local Raspberry Pi.

**Tech Stack:** Python 3.12, `python-telegram-bot`, `google-genai>=3.8.0`, `aiosqlite`, `httpx`, `pydantic`, `pytest`, `ruff`.

**Spec:** `docs/superpowers/specs/2026-12-28-v030-power-assistant-design.md`

## Global Constraints
- Never commit personal PII (email, NIE, phone, address, school name) or credentials to the public GitHub repository.
- Never speak monetary amounts, IBANs, or personal ID numbers aloud over Alexa.
- Keep `gmail.modify`, `drive.file`, `calendar.events` as the only OAuth scopes.
- Preserve backwards compatibility for existing SQLite databases (`ALTER TABLE` / `CREATE TABLE IF NOT EXISTS`) and existing `"07_Colegio_y_Familia"` documents.
- Every task follows strict RED → GREEN → Refactor TDD; run `pytest` and `ruff check` before committing.

## Review Focus
1. **Profile privacy & accidental overwrite:** Auto-extracting profile fields from an email or random photo must NEVER overwrite a manually verified NIE/phone/address or leak `bank_iban` into unrelated emails (e.g., school excuse notes). Covered in Task 1 & Task 2.
2. **Missing or oversized Drive attachments:** Asking to attach a document that doesn't exist in Drive (or exceeds 10 MB / 3 files) must NEVER crash draft creation or silently send an email without warning Veruska in the preview. Covered in Task 2.
3. **Follow-up false alarms & reply detection:** Sending a follow-up must count *business days* (Mon–Fri), skip threads that already received an external reply (ignoring Veruska's own `SENT` messages), and only alert once (`reminded`). Covered in Task 3.
4. **Price-hike math edge cases:** Comparing a new bill against a prior bill must ignore different currencies, `0`/negative amounts, and tiny absolute increases (`< 5 EUR` like `1.99 -> 2.49`) so Veruska isn't spammed for 50-cent changes. Covered in Task 5.
5. **Alexa privacy & quiet hours:** Morning Alexa announcements must NEVER fire outside `09:30–11:30 Europe/Madrid`, must NEVER include euro amounts or IBAN/NIE strings, and must never fail the Telegram morning brief if Alexa is unreachable. Covered in Task 6.

---

### Task 1: Local Identity Vault (`user_profile` DB, `/perfil`, Profile Auto-Extract & Chat Answers)

**Files:**
- Modify: `veruska_admin_bot/src/veruska_bot/models.py`
- Modify: `veruska_admin_bot/src/veruska_bot/db.py`
- Modify: `veruska_admin_bot/src/veruska_bot/ai_engine.py`
- Modify: `veruska_admin_bot/src/veruska_bot/orchestrator.py`
- Modify: `veruska_admin_bot/src/veruska_bot/telegram_bot.py`
- Test: `tests/test_v030_profile.py`

**Interfaces:**
- Produces in `models.py`:
  - `PROFILE_FIELDS: dict[str, str]` (canonical key -> Spanish label)
  - `TriageResult.extracted_profile: dict[str, str] = Field(default_factory=dict)`
- Produces in `db.py`:
  - `Database.set_profile_field(key: str, value: str, source_doc_id: int | None = None, overwrite: bool = True) -> bool`
  - `Database.delete_profile_field(key: str) -> bool`
  - `Database.get_profile() -> dict[str, str]`
- Produces in `ai_engine.py`:
  - `compose_formal_reply(..., profile_context: dict[str, str] | None = None)`
  - `understand_chat_or_voice(..., profile_summary: str = "")`
- Produces in `telegram_bot.py`:
  - `TelegramAssistant.cmd_perfil(update, context)` registered for `/perfil` and `/datos`

- [ ] **Step 1: Write failing tests in `tests/test_v030_profile.py`**
  - Test `set_profile_field` with `overwrite=False` (auto-extract) preserves an already-set manual NIE, while `overwrite=True` (`/perfil nie ...`) updates it and `delete_profile_field` removes it.
  - Test `cmd_perfil` displays copyable `<code>` fields, sets a field via `/perfil nie Y1234567X`, and deletes via `/perfil borrar nie`.
  - Test `compose_formal_reply` passes non-sensitive profile fields (never injecting `bank_iban` when context is about school/absence).
- [ ] **Step 2: Run `pytest tests/test_v030_profile.py -v` and confirm FAIL**
- [ ] **Step 3: Implement `user_profile` table + methods, `TriageResult.extracted_profile`, orchestrator non-destructive auto-save (`overwrite=False`), `ai_engine` profile context filtering, and `/perfil` command**
- [ ] **Step 4: Run `pytest tests/test_v030_profile.py -v` and confirm PASS**
- [ ] **Step 5: Commit Task 1**

---

### Task 2: Smart Drive Attachments in Email Replies & Drafts

**Files:**
- Modify: `veruska_admin_bot/src/veruska_bot/models.py`
- Modify: `veruska_admin_bot/src/veruska_bot/db.py`
- Modify: `veruska_admin_bot/src/veruska_bot/gmail_service.py`
- Modify: `veruska_admin_bot/src/veruska_bot/telegram_bot.py`
- Test: `tests/test_v030_attachments.py`

**Interfaces:**
- Produces in `models.py`:
  - `ChatIntentResult.attachment_queries: list[str] = Field(default_factory=list)`
- Produces in `db.py`:
  - `draft_replies` column `attachment_doc_ids TEXT NOT NULL DEFAULT '[]'`
  - `create_draft_reply(..., attachment_doc_ids: list[int] | None = None)`
- Produces in `gmail_service.py`:
  - `GmailService._build_raw_mime(..., attachments: list[Attachment] | None = None) -> str`
  - `GmailService.send_email(..., attachments: list[Attachment] | None = None) -> tuple[str, str]` (returns `(message_id, thread_id)`) — wait: preserve backwards-compatible return or update all callers cleanly (`send_email_with_thread` vs returning `dict`/`tuple` — let's keep `send_email` returning `str` and add `send_email_detailed(...) -> tuple[str, str]` OR return `str` and inspect callers! Checking callers: only `telegram_bot.py` and `tests/test_gmail_service.py` + `tests/test_telegram_bot.py` call `send_email`! Adding `send_email_detailed` returning `(message_id, thread_id)` keeps 100% backwards compatibility with existing tests while giving Task 3 both IDs cleanly!)
  - `GmailService.create_draft(..., attachments: list[Attachment] | None = None) -> str`

- [ ] **Step 1: Write failing tests in `tests/test_v030_attachments.py`**
  - Test `_build_raw_mime` with a PDF `Attachment` produces `multipart/mixed` wrapping `multipart/alternative` (plain+HTML) + `application/pdf` attachment with filename.
  - Test resolving attachment queries (`["NIE", "inexistente"]`) attaches found Drive doc IDs, warns Veruska in `_send_draft_preview` about `"inexistente"`, enforces max 3 attachments / 10 MB cap, and downloads + sends attachment bytes when Veruska taps `send:<draft_id>`.
- [ ] **Step 2: Run `pytest tests/test_v030_attachments.py -v` and confirm FAIL**
- [ ] **Step 3: Implement `attachment_queries`, `attachment_doc_ids` DB column, MIME attachment support in `gmail_service.py`, and Drive resolution + preview + send in `telegram_bot.py`**
- [ ] **Step 4: Run `pytest tests/test_v030_attachments.py tests/test_gmail_service.py tests/test_telegram_bot.py -v` and confirm PASS**
- [ ] **Step 5: Commit Task 2**

---

### Task 3: 5-Business-Day Sent Email Follow-Up Tracker

**Files:**
- Modify: `veruska_admin_bot/src/veruska_bot/db.py`
- Modify: `veruska_admin_bot/src/veruska_bot/gmail_service.py`
- Modify: `veruska_admin_bot/src/veruska_bot/scheduler.py`
- Modify: `veruska_admin_bot/src/veruska_bot/telegram_bot.py`
- Modify: `veruska_admin_bot/src/veruska_bot/main.py`
- Test: `tests/test_v030_followups.py`

**Interfaces:**
- Produces in `db.py`:
  - `draft_replies` columns `sent_at TEXT`, `sent_thread_id TEXT`, `sent_message_id TEXT`, `followup_status TEXT NOT NULL DEFAULT 'none'`
  - `Database.mark_draft_sent(draft_id: int, sent_message_id: str, sent_thread_id: str | None, sent_at: str) -> None`
  - `Database.list_watching_sent_drafts() -> list[dict[str, Any]]`
  - `Database.update_draft_followup_status(draft_id: int, followup_status: str) -> None`
- Produces in `gmail_service.py`:
  - `GmailService.send_email_detailed(to_email, subject, body, thread_id=None, reply_to_message_id=None, attachments=None) -> tuple[str, str]`
  - `GmailService.has_external_reply(thread_id: str, sent_message_id: str) -> bool`
- Produces in `scheduler.py`:
  - `business_days_elapsed(start_dt: datetime, end_dt: datetime) -> int`
  - `SchedulerEngine.run_sent_email_followups(now: datetime) -> int`
- Produces in `telegram_bot.py`:
  - `send_veruska_email_followup(draft: dict[str, Any]) -> None` with `[🔁 Relanzar email]` (`fup_retry:<draft_id>`) and `[✅ Ya respondieron]` (`fup_done:<draft_id>`)

- [ ] **Step 1: Write failing tests in `tests/test_v030_followups.py`**
  - Test `business_days_elapsed` skips Sat/Sun (e.g., Mon → next Mon = 5 business days; Thu → Tue = 3 business days).
  - Test `has_external_reply` returns `False` when only `SENT` messages exist, and `True` when a newer non-`SENT` message arrives in the thread.
  - Test `run_sent_email_followups`: ignores <5 business days, marks `replied` if external reply found, sends 1 notification and marks `reminded` at >=5 business days (no duplicate alert on next tick).
  - Test callbacks `fup_retry:<id>` (creates polite follow-up draft preview in same thread/language) and `fup_done:<id>` (marks `dismissed` and deletes message).
- [ ] **Step 2: Run `pytest tests/test_v030_followups.py -v` and confirm FAIL**
- [ ] **Step 3: Implement DB columns/methods, Gmail `send_email_detailed` + `has_external_reply`, scheduler follow-up tick, Telegram callbacks, and `main.py` wiring**
- [ ] **Step 4: Run `pytest tests/test_v030_followups.py -v` and confirm PASS**
- [ ] **Step 5: Commit Task 3**

---

### Task 4: Aythana School Mode (`07_Escuela_Aythana`)

**Files:**
- Modify: `veruska_admin_bot/src/veruska_bot/models.py`
- Modify: `veruska_admin_bot/src/veruska_bot/barcelona_guide.py`
- Modify: `veruska_admin_bot/src/veruska_bot/ai_engine.py`
- Modify: `veruska_admin_bot/src/veruska_bot/telegram_bot.py`
- Test: `tests/test_v030_school.py`

**Interfaces:**
- Produces in `models.py`: `"07_Escuela_Aythana"` in `DRIVE_CATEGORIES` (while keeping `"07_Colegio_y_Familia"` valid)
- Produces in `barcelona_guide.py`: dedicated school / AMPA / menjador / Consorci d'Educació de Barcelona guide entry (`https://www.edubcn.cat/`) matched before generic `Generalitat`
- Produces in `ai_engine.py`: triage prompt rules routing Aythana/school emails to `07_Escuela_Aythana` with Catalan→Spanish translation & calendar event extraction; Catalan default for school absence/reply drafts

- [ ] **Step 1: Write failing tests in `tests/test_v030_school.py`**
  - Test `TriageResult` accepts `"07_Escuela_Aythana"` AND backwards-compatible `"07_Colegio_y_Familia"`.
  - Test `lookup_barcelona_guide("Escola Pública", "Absència escolar d'Aythana / AMPA")` returns the Consorci d'Educació / Escola guide (`edubcn.cat`).
  - Test `_start_ad_hoc_draft` for recipient `"escuela de Aythana"` or `"colegio"` chooses target language `"ca"`.
- [ ] **Step 2: Run `pytest tests/test_v030_school.py -v` and confirm FAIL**
- [ ] **Step 3: Implement category, Barcelona school guide, AI triage/school instructions, and Telegram Catalan school default**
- [ ] **Step 4: Run `pytest tests/test_v030_school.py -v` and confirm PASS**
- [ ] **Step 5: Commit Task 4**

---

### Task 5: Budget Guardian (`/gastos`, Hike Detection, Free-Trial Cancellation Alerts & Monthly HA Sensor)

**Files:**
- Modify: `veruska_admin_bot/src/veruska_bot/models.py`
- Modify: `veruska_admin_bot/src/veruska_bot/db.py`
- Modify: `veruska_admin_bot/src/veruska_bot/ai_engine.py`
- Modify: `veruska_admin_bot/src/veruska_bot/orchestrator.py`
- Modify: `veruska_admin_bot/src/veruska_bot/ha_bridge.py`
- Modify: `veruska_admin_bot/src/veruska_bot/telegram_bot.py`
- Modify: `veruska_admin_bot/src/veruska_bot/main.py`
- Test: `tests/test_v030_budget.py`

**Interfaces:**
- Produces in `models.py`: `TriageResult.is_free_trial: bool = False`
- Produces in `db.py`:
  - `Database.get_previous_org_amount(sender_org: str, currency: str, exclude_doc_id: int) -> float | None`
  - `Database.get_monthly_spending(year_month: str) -> dict[str, Any]` (`total_eur`, `by_category`, `items`)
- Produces in `orchestrator.py`:
  - `compute_price_hike_pct(prev_amount: float | None, new_amount: float | None) -> int | None` (returns percentage int only when increase `>= 20%` and `new - prev >= 5.0`)
  - Free-trial auto-task (`task_kind="trial_cancel"`, due 3 days before charge or due_date if <=3 days away)
- Produces in `ha_bridge.py`:
  - `publish_dashboard_sensors(active_tasks, monthly_spend_eur: float | None = None)` also pushes `sensor.veruska_depenses_mois_eur`
- Produces in `telegram_bot.py`:
  - `cmd_gastos` registered for `/gastos` and `/depenses`

- [ ] **Step 1: Write failing tests in `tests/test_v030_budget.py`**
  - Test `compute_price_hike_pct`: `50 -> 65` returns `30`, `50 -> 55` returns `None` (<20%), `1.99 -> 2.99` returns `None` (<5 EUR delta), `0 -> 50` returns `None`.
  - Test `orchestrator` attaches hike warning when Endesa jumps `60 -> 84 EUR`, and creates `trial_cancel` task 3 days before a free trial charge.
  - Test `get_monthly_spending("2026-12")` sums EUR documents accurately and `cmd_gastos` renders clean visual summary.
  - Test `publish_dashboard_sensors` publishes `sensor.veruska_depenses_mois_eur`.
- [ ] **Step 2: Run `pytest tests/test_v030_budget.py -v` and confirm FAIL**
- [ ] **Step 3: Implement DB queries, hike & trial detection in orchestrator, `/gastos` command, and `sensor.veruska_depenses_mois_eur`**
- [ ] **Step 4: Run `pytest tests/test_v030_budget.py tests/test_ha_bridge.py -v` and confirm PASS**
- [ ] **Step 5: Commit Task 5**

---

### Task 6: Calm Privacy-Safe Alexa Morning Announcements + v0.3.0 Release Bump

**Files:**
- Modify: `veruska_admin_bot/src/veruska_bot/scheduler.py`
- Modify: `veruska_admin_bot/config.yaml`
- Modify: `veruska_admin_bot/README.md`
- Test: `tests/test_v030_alexa.py`

**Interfaces:**
- Produces in `scheduler.py`:
  - `build_privacy_safe_alexa_morning_message(items: list[dict[str, Any]]) -> str` (strips/omits all amounts, IBANs, NIEs; announces calm Spanish morning cue)
  - `run_morning_brief_if_due(now)` calls `ha.send_alexa_alert(...)` best-effort after sending Telegram morning brief (failure never rolls back or blocks Telegram brief).

- [ ] **Step 1: Write failing tests in `tests/test_v030_alexa.py`**
  - Test `build_privacy_safe_alexa_morning_message` never contains euro amounts (`41.88`, `€`, `EUR`), IBAN (`ES91`), or NIE (`Y1234567X`).
  - Test `run_morning_brief_if_due` at `09:45` calls both `send_veruska_morning` and `ha.send_alexa_alert`, and succeeds even if `send_alexa_alert` raises/returns `False`; does NOT fire at `08:00` or when `items` is empty.
- [ ] **Step 2: Run `pytest tests/test_v030_alexa.py -v` and confirm FAIL**
- [ ] **Step 3: Implement calm privacy-safe Alexa announcement in `scheduler.py`, update `veruska_admin_bot/config.yaml` to `0.3.0` (with default suggestion `notify.alexa_media_echo_pop_salon` documented in `README.md`)**
- [ ] **Step 4: Run full suite `pytest -q` and `ruff check`**
- [ ] **Step 5: Commit Task 6**
