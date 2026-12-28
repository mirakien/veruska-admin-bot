# Assistant Admin Veruska v0.3.0 — Power Assistant Design

**Status:** Approved by user (2026-12-28)
**Scope:** 6 high-impact features making the assistant indispensable for Veruska's daily Barcelona admin, Aythana's school, budget protection, and calm smart-home alerts.

## Intent & Why
v0.2.2 reliably monitors Gmail/Trash, archives to Drive + Google Sheet, syncs HA sensors, speaks Spanish TTS, and sends polished HTML emails. Six friction points remain in daily life:
1. Veruska still has to hunt for her NIE, CatSalut number, address, or phone whenever she writes to banks/administrations.
2. When CaixaBank or an administration asks for her NIE or last bill, she cannot attach Drive documents via voice/text.
3. Sent formal emails (e.g. CaixaBank) can go unanswered for days and fall through the cracks.
4. Aythana's Catalan school emails (absences, trips, authorizations, meetings) deserve dedicated filing, calendar sync, and 1-voice-note Catalan reply drafting.
5. Hidden bill hikes (>20%) and expiring free trials / subscriptions slip past unnoticed.
6. The existing Home Assistant Alexa bridge (`notify.alexa_media_echo_pop_salon`) is not yet wired into the 09:30 morning brief for calm same-day reminders.

## Approaches Considered
- **Selected — Native in-add-on extension (100% local on Raspberry Pi):** Extend existing SQLite, Gmail/Drive/Calendar services, Gemini prompts, Scheduler, Telegram UI, and HA Bridge. Zero new external servers, zero new Google OAuth scopes (`gmail.modify` and `drive.file` already cover thread reply checks and MIME attachments), single 1-click HA add-on update, and sensitive profile data stays strictly local on the Pi.
- **Rejected — External n8n workflows + cloud DB:** Splits logic across two systems, duplicates Google OAuth tokens, and weakens privacy for Veruska's identity vault.

## Approved Design (6 Features)

### 1. Local Identity Vault (`/perfil`)
- New SQLite table `user_profile (field_key PRIMARY KEY, field_label, field_value, source_doc_id, updated_at)` stored strictly locally on the Pi.
- Supported keys: `full_name`, `nie`, `phone`, `address`, `catsalut_tsi`, `bank_iban`, `child_name`, `school_name`, `school_class`, `school_email`.
- Auto-extracted (non-destructive upsert: only fills blank or explicitly updated fields) when Veruska uploads ID/padrón/CatSalut/school photos or emails (`TriageResult.extracted_profile: dict[str, str]`).
- Commands & chat:
  - `/perfil` shows all stored fields in clean HTML with 1-tap copyable `<code>` values (and usage hint `/perfil nie Y1234567X` or `/perfil borrar nie`).
  - Asking `"¿Cuál es mi NIE?"` / `"mi número de CatSalut"` in chat/voice answers directly from the local profile with copyable `<code>` value.
- Formal email drafting (`compose_formal_reply`) receives relevant non-empty profile fields so CaixaBank/school/admin emails are complete without fake placeholders (never dumps bank IBAN unless the request is about payments/refunds).

### 2. Smart Drive Attachments in Email Replies
- `ChatIntentResult` gains `attachment_queries: list[str]` (e.g. `["NIE", "factura luz"]`), and `draft_replies` stores `attachment_doc_ids` (JSON list of document IDs).
- When composing a reply (via voice/text `"adjunta mi NIE y el padrón"` or during reply flow), the bot searches `documents` for each requested query, stores matching `doc_id`s on the draft, and lists attached filenames clearly in `_send_draft_preview` (`📎 Adjuntos: ...`) BEFORE Veruska taps `[📤 Enviar email]` or `[📝 Guardar borrador]`.
- `GmailService._build_raw_mime`, `send_email`, and `create_draft` accept `attachments: list[Attachment] | None = None` and attach them cleanly as MIME attachments alongside the `multipart/alternative` (plain + HTML) body.
- Hard safety cap: max 3 attachments, max 10 MB total; if a requested document isn't found in Drive, the preview explicitly warns Veruska so she is never surprised.

### 3. 5-Business-Day Sent Email Follow-Up Tracker
- `draft_replies` gains `sent_at TEXT`, `sent_thread_id TEXT`, `sent_message_id TEXT`, `followup_status TEXT NOT NULL DEFAULT 'none'` (`none` | `watching` | `replied` | `reminded` | `dismissed`).
- On `[📤 Enviar email]`, `GmailService.send_email` returns `(message_id, thread_id)` and DB marks `sent_at`, `sent_thread_id`, `followup_status = 'watching'`.
- `GmailService.has_external_reply(thread_id, after_message_id)` inspects the Gmail thread for any message after `sent_message_id` not sent by `me` (`SENT` label absent).
- Scheduler runs `run_sent_email_followups(now)` during daytime (`09:00–20:30`): after **5 business days** (Mon–Fri) without reply, marks `reminded` and notifies Veruska with `[🔁 Relanzar email]` (generates polite follow-up draft in the same thread/language) and `[✅ Ya respondieron]` (marks `dismissed` + deletes message).

### 4. Aythana School Mode (`07_Escuela_Aythana`)
- Add `"07_Escuela_Aythana"` to `DRIVE_CATEGORIES` (keeping `"07_Colegio_y_Familia"` for backwards compatibility with existing archived docs!).
- Dedicated Barcelona guide entry in `barcelona_guide.py` for Catalan school / AMPA / Menjador / Consorci d'Educació de Barcelona (`https://www.edubcn.cat/`).
- Triage prompt explicitly classifies Aythana / escola / col·legi / AMPA / menjador / absència / sortida emails into `07_Escuela_Aythana`, translates Catalan → simple warm Spanish, and extracts `calendar_event` for parent meetings, field trips, and school holidays.
- Formal reply drafting defaults to polite Catalan (`ca`) when replying to Catalan school emails or when Veruska asks to write to Aythana's school (e.g. absence excuse note via voice).

### 5. Budget Guardian (`/gastos`, Hike Detection & Free-Trial Alerts)
- `Database.get_previous_org_amount(sender_org, exclude_doc_id)` compares each newly archived bill against the most recent prior bill for the same `sender_org` (same currency). If increase is `>= 20%` and `>= 5 EUR`, appends a clear warning badge (`📈 Subió un X% respecto a tu recibo anterior`) to Veruska's card.
- `TriageResult.is_free_trial: bool = False` (or renewal/trial detection): when a free trial / auto-renewal has a `due_date`, creates a high-priority cancellation reminder task (`task_kind = "trial_cancel"`) 3 days before charge (`D-3`).
- New command `/gastos` (aliases `/depenses`): shows current month & previous month spending by category + total in EUR + top recurring charges in scannable emoji layout.
- New Home Assistant sensor **`sensor.veruska_depenses_mois_eur`** pushed alongside existing 3 dashboard sensors.

### 6. Calm Alexa Morning Announcements (`notify.alexa_media_echo_pop_salon`)
- When `run_morning_brief_if_due(now)` fires at `09:30–11:30 Europe/Madrid` (ONLY on days with today/overdue items or appointments) AND `ha.enable_alexa` is enabled:
  - Calls `ha.send_alexa_alert(...)` with a **privacy-safe, calm 1-sentence Spanish announcement** (NO bank amounts, NO IBAN, NO NIE/personal IDs spoken aloud — only appointment title/prep or generic count of important tasks, e.g. *"Buenos días Veruska. Hoy tienes 2 asuntos importantes en tu Telegram. ¡Que tengas un buen día!"* or *"Buenos días Veruska. Hoy tienes una cita importante y recuerda revisar tu Telegram."*).
- Default suggested service in `config.yaml` README/description: `notify.alexa_media_echo_pop_salon` (existing `enable_alexa_alerts` & `ha_alexa_notify_service` options already exist in `config.yaml`).

## Global Constraints
- Privacy: Never commit `bordaveruska@gmail.com`, NIE, personal phone/address, tokens, or secrets to GitHub. Never speak financial amounts or personal IDs over Alexa.
- No new Google OAuth scopes required (`gmail.modify`, `drive.file`, `calendar.events` remain unchanged).
- Strict TDD + Ruff zero warnings + independent whole-branch review before pushing `0.3.0`.
- Keep Veruska's warm `tú` Spanish scannable emoji layout and Karim's quiet French safety-net rules intact.
