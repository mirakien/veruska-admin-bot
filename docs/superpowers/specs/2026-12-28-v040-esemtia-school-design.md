# Assistant Admin Veruska v0.4.0 — Esemtia School Module Design

**Status:** Approved by user (2026-12-28 — Piste 1)
**Scope:** Complete Esemtia (`edu.esemtia.com`) school tracking for Aythana without brittle browser login scraping (incompatible with "Login with Google" anti-bot/2FA).

## Intent & Why
Aythana's school uses Esemtia (`edu.esemtia.com`) with "Login with Google", which blocks headless browser logins. By combining Esemtia email notifications (into `bordaveruska@gmail.com`), report-card PDF/screenshot uploads in Telegram, and an optional Esemtia iCal calendar URL, Veruska and Karim get reliable 24/7 tracking of grades, teacher feedback, absences, homework, and exams.

## Approved Design
1. **Structured School Persistence (`school_grades` & `school_events`)**
   - `school_grades`: `(id, document_id, subject, grade_text, grade_numeric, term, comment_es, is_below_average, recorded_date, created_at)` with normalized upsert per `(LOWER(subject), LOWER(COALESCE(term, '')))` so re-sending a report card updates rather than duplicates entries.
   - `school_events`: `(id, document_id, source_uid UNIQUE, event_type, title_es, event_date, summary_es, created_at)` covering `exam`, `homework`, `absence`, `trip`, `meeting`, `message`.
2. **Automatic Esemtia Extraction (Gmail + Bulletin PDFs / Screenshots)**
   - Typed Pydantic models `SchoolGradeEntry` and `SchoolEventEntry` on `TriageResult` (strictly Gemini `response_schema`-safe, no `additionalProperties`).
   - Gemini extracts all subjects, numeric/Catalan grades (`NA`/`AS`/`AN`/`AE`, `0–10`), translated Catalan→Spanish teacher comments, and flags `is_below_average` (`< 5.0` or `NA` / `Insuficient` / `Suspenso`).
   - Discreet French Telegram alert to Karim whenever a new **absence** or **below-average grade** is detected (suppressed during historical `/scan`).
3. **Optional Esemtia iCal Feed Sync (`esemtia_ical_url`)**
   - Lightweight pure-Python RFC 5545 `.ics` parser (zero new dependencies, supports `http://`/`https://`, 2 MB response cap, line unfolding, UTC/local `DTSTART`/`DTEND`).
   - Syncs hourly when configured in HA add-on options, storing upcoming exams/trips/meetings into `school_events` (deduplicated by `UID`) and Google Calendar.
4. **Telegram Commands (`/notas` & `/colegio`)**
   - `/notas` (aliases `/notes`, `/boletin`): visual report card by term with 🌟 (≥8 / AE / AN / Excel·lent / Notable), ✅ (5–7.9 / AS / Aprobado), ⚠️ (<5 / NA / Insuficient) + short translated teacher remarks.
   - `/colegio` (aliases `/escola`, `/esemtia`, `/aythana`): upcoming exams/homework/trips, recent absences, latest translated school messages, and setup hint.

## Global Constraints
- Zero new Google OAuth scopes; zero new third-party Python dependencies.
- All Gemini structured models must emit clean `Type.OBJECT` schemas without `additionalProperties`.
- Never commit private school URLs, emails, or student data to the public GitHub repository.
- Preserve all existing v0.3.2 behavior and tests.
