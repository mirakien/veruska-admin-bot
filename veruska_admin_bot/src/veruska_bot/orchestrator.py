from __future__ import annotations

import asyncio
import email.utils
import logging
import mimetypes
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from veruska_bot.ai_engine import AIAnalysisError, AIEngine
from veruska_bot.barcelona_guide import lookup_barcelona_guide
from veruska_bot.calendar_sync import CalendarSync
from veruska_bot.db import Database
from veruska_bot.drive_archiver import (
    DriveArchiver,
    build_archive_filename,
    render_summary_pdf,
)
from veruska_bot.gmail_service import GmailService
from veruska_bot.ha_bridge import HomeAssistantBridge
from veruska_bot.models import EmailMessage, TriageResult
from veruska_bot.scheduler import compute_daytime_grace_until, is_within_quiet_daytime

logger = logging.getLogger(__name__)


_RECURRING_HIKE_CATEGORIES = frozenset(
    {
        "01_Salud_y_Seguros",
        "04_Banco_y_Finanzas",
        "05_Vivienda_y_Suministros",
        "06_Facturas_y_Pagos",
    }
)


def _parse_email_dt(msg: EmailMessage, tz: ZoneInfo) -> datetime | None:
    if not msg.received_at:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(msg.received_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(tz)
    except (TypeError, ValueError):
        return None


def _resolve_email_doc_date(msg: EmailMessage, fallback_iso: str, tz: ZoneInfo) -> str:
    dt = _parse_email_dt(msg, tz)
    return dt.date().isoformat() if dt is not None else fallback_iso


def _order_oldest_first(msgs: list[EmailMessage], tz: ZoneInfo) -> list[EmailMessage]:
    """Sort messages with Date headers oldest-first; preserve original order if undated."""
    if not any(m.received_at for m in msgs):
        return msgs
    sentinel = datetime.max.replace(tzinfo=tz)
    indexed = [( _parse_email_dt(m, tz) or sentinel, idx, m) for idx, m in enumerate(msgs)]
    indexed.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in indexed]


def compute_price_hike_pct(prev_amount: float | None, new_amount: float | None) -> int | None:
    """Return integer percentage hike when a bill rises by >=20% AND at least 5 EUR/units."""
    if prev_amount is None or new_amount is None:
        return None
    if prev_amount <= 0 or new_amount <= prev_amount:
        return None
    delta = round(new_amount - prev_amount, 2)
    pct = (delta / prev_amount) * 100.0
    if delta < 5.0 or pct < 20.0:
        return None
    return round(pct)


class AdminOrchestrator:
    """Coordinates end-to-end email (INBOX + TRASH) and paper-mail processing."""

    def __init__(
        self,
        db: Database,
        gmail: GmailService,
        drive: DriveArchiver,
        ai: AIEngine,
        calendar: CalendarSync | None,
        ha: HomeAssistantBridge | None,
        notify_veruska: Callable[..., Awaitable[Any]],
        notify_karim_school: Callable[..., Awaitable[Any]] | None = None,
        lookback_days: int = 7,
        timezone: str = "Europe/Madrid",
    ) -> None:
        self.db = db
        self.gmail = gmail
        self.drive = drive
        self.ai = ai
        self.calendar = calendar
        self.ha = ha
        self.notify_veruska = notify_veruska
        self.notify_karim_school = notify_karim_school
        self.lookback_days = lookback_days
        self.timezone = timezone
        self._poll_lock = asyncio.Lock()

    def _compute_grace_if_short_notice(
        self, triage: TriageResult, now: datetime
    ) -> str | None:
        if triage.urgency not in ("high", "critical") or not triage.due_date:
            return None
        tz = ZoneInfo(self.timezone)
        local_now = now.astimezone(tz)
        try:
            due_d = date.fromisoformat(triage.due_date[:10])
        except ValueError:
            return None
        deadline_dt = datetime.combine(due_d, time(20, 30), tzinfo=tz)
        if (deadline_dt - local_now) <= timedelta(hours=48):
            return compute_daytime_grace_until(local_now, grace_hours=6, timezone=self.timezone).isoformat()
        return None

    async def _archive_email_to_drive(
        self, msg: EmailMessage, triage: TriageResult, doc_date: str
    ) -> tuple[str | None, str | None]:
        year = doc_date[:4]
        primary_file_id: str | None = None
        primary_link: str | None = None

        for idx, att in enumerate(msg.attachments):
            ext = Path(att.filename).suffix or (mimetypes.guess_extension(att.mime_type) or ".bin")
            suffix = f"_{idx + 1}" if idx > 0 else ""
            fname = build_archive_filename(doc_date, triage.sender_org, f"{triage.title_es}{suffix}", ext)
            fid, link = await self.drive.upload_bytes(
                triage.category, year, fname, att.data, att.mime_type
            )
            if primary_file_id is None:
                primary_file_id, primary_link = fid, link

        # Always store a readable summary PDF so emails without attachments (or with Catalan body) remain searchable/retrievable
        pdf_bytes = render_summary_pdf(
            title=triage.title_es,
            sender_org=triage.sender_org,
            doc_date=doc_date,
            summary_es=triage.summary_es,
            original_text=f"De: {msg.sender}\nAsunto: {msg.subject}\n\n{msg.body_text}",
        )
        pdf_name = build_archive_filename(doc_date, triage.sender_org, f"{triage.title_es}_resumen", ".pdf")
        sum_fid, sum_link = await self.drive.upload_bytes(
            triage.category, year, pdf_name, pdf_bytes, "application/pdf"
        )
        if primary_file_id is None:
            primary_file_id, primary_link = sum_fid, sum_link
        return primary_file_id, primary_link

    async def refresh_dashboards(self) -> None:
        """Best-effort sync of Home Assistant finance sensors and Drive native Google Sheet."""
        try:
            active_tasks = await self.db.list_active_tasks()
            if self.ha is not None:
                ym = datetime.now(ZoneInfo(self.timezone)).strftime("%Y-%m")
                monthly = await self.db.get_monthly_spending(ym)
                await self.ha.publish_dashboard_sensors(
                    active_tasks, monthly_spend_eur=monthly["total_eur"]
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed refreshing HA dashboard sensors: %s", exc)

        try:
            finance_rows = await self.db.list_finance_rows()
            if finance_rows and hasattr(self.drive, "sync_finance_sheet"):
                existing_id = await self.db.get_state("finance_sheet_file_id")
                fid, _ = await self.drive.sync_finance_sheet(finance_rows, existing_file_id=existing_id)
                if fid and fid != existing_id:
                    await self.db.set_state("finance_sheet_file_id", fid)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed refreshing Drive finance Google Sheet: %s", exc)

    async def _maybe_create_appointment_prep_task(
        self,
        doc_id: int,
        triage: TriageResult,
        local_now: datetime,
    ) -> None:
        if triage.classification != "appointment":
            return
        appt_date_str = triage.due_date or (
            triage.calendar_event.start_iso[:10] if triage.calendar_event else None
        )
        if not appt_date_str:
            return
        try:
            appt_date = date.fromisoformat(appt_date_str[:10])
        except ValueError:
            return
        prep_date = appt_date - timedelta(days=1)
        if prep_date < local_now.date():
            return
        guide = lookup_barcelona_guide(triage.sender_org, f"{triage.title_es} {triage.summary_es}")
        if guide:
            papers = ", ".join(guide.checklist)
            desc = f"Mañana tienes «{triage.title_es}». Prepara: {papers}."
        else:
            desc = f"Mañana tienes «{triage.title_es}». Revisa los papeles que necesitas llevar."
        await self.db.create_task(
            document_id=doc_id,
            title_es=f"Preparar papeles: {triage.title_es}",
            description_es=desc,
            category=triage.category,
            urgency="medium",
            amount=None,
            currency=None,
            due_date=prep_date.isoformat(),
            created_at=local_now.isoformat(),
            task_kind="prep_reminder",
        )

    async def _create_free_trial_cancel_task(
        self,
        doc_id: int,
        triage: TriageResult,
        local_now: datetime,
        *,
        silent: bool = False,
        needs_initial_alert: bool = False,
    ) -> int | None:
        if not triage.is_free_trial or not triage.due_date:
            return None
        try:
            charge_date = date.fromisoformat(triage.due_date[:10])
        except ValueError:
            return None
        cancel_by = max(charge_date - timedelta(days=3), local_now.date())
        amt_txt = (
            f" ({triage.amount:.2f} {triage.currency or 'EUR'})"
            if triage.amount is not None
            else ""
        )
        tid = await self.db.create_task(
            document_id=doc_id,
            title_es=f"Cancelar prueba gratuita si no la usas: {triage.sender_org}",
            description_es=(
                f"Tu prueba gratuita de {triage.sender_org} termina el {charge_date.isoformat()}{amt_txt}. "
                "Cancela antes si no quieres que te cobren."
            ),
            category=triage.category,
            urgency="high",
            amount=triage.amount,
            currency=triage.currency,
            due_date=cancel_by.isoformat(),
            created_at=local_now.isoformat(),
            needs_initial_alert=needs_initial_alert,
            task_kind="trial_cancel",
        )
        if silent and charge_date < local_now.date():
            await self.db.mark_reminder_stage_sent(tid, "OVERDUE")
            await self.db.mark_reminder_stage_sent(tid, "D0")
            await self.db.mark_task_escalated(tid, local_now.isoformat())
        return tid

    async def _persist_school_data_and_notify(
        self,
        doc_id: int,
        triage: TriageResult,
        doc_date: str,
        source_prefix: str,
        *,
        silent: bool = False,
    ) -> int:
        from veruska_bot.models import SchoolEventEntry

        grades = list(triage.school_grades or [])
        events = list(triage.school_events or [])
        grades_saved, newly_failing = (
            await self.db.upsert_school_grades(doc_id, grades, recorded_date=doc_date)
            if grades
            else (0, [])
        )
        new_absences: list[Any] = []
        for ev in events:
            stu_part = str(getattr(ev, "student_name", "") or "").strip().lower()[:30]
            ev_key = f"ev:{stu_part}:{ev.event_type}:{ev.event_date or doc_date}:{ev.title_es.strip().lower()[:80]}"
            _, is_new = await self.db.record_school_event_with_status(
                doc_id, ev, source_uid=ev_key
            )
            if is_new and ev.event_type == "absence":
                new_absences.append(ev)
        if not events and triage.category in ("07_Escuela_Aythana", "07_Colegio_y_Familia"):
            await self.db.record_school_event_with_status(
                doc_id,
                SchoolEventEntry(
                    event_type="message",
                    title_es=triage.title_es,
                    event_date=triage.due_date or doc_date,
                    summary_es=triage.summary_es,
                ),
                source_uid=f"{source_prefix}:msg",
            )

        if not silent and self.notify_karim_school is not None and (newly_failing or new_absences):
            try:
                await self.notify_karim_school(
                    title_es=triage.title_es,
                    summary_es=triage.summary_es,
                    failing_grades=newly_failing,
                    absences=new_absences,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed sending Karim school alert: %s", exc)
        return grades_saved

    async def poll_gmail_once(
        self,
        now: datetime,
        *,
        lookback_days_override: int | None = None,
        max_results: int = 100,
        silent: bool = False,
    ) -> dict[str, Any]:
        async with self._poll_lock:
            return await self._poll_gmail_locked(
                now,
                lookback_days_override=lookback_days_override,
                max_results=max_results,
                silent=silent,
            )

    async def _poll_gmail_locked(
        self,
        now: datetime,
        *,
        lookback_days_override: int | None = None,
        max_results: int = 100,
        silent: bool = False,
    ) -> dict[str, Any]:
        tz = ZoneInfo(self.timezone)
        local_now = now.astimezone(tz)
        doc_date = local_now.date().isoformat()
        effective_days = lookback_days_override or self.lookback_days

        stats: dict[str, Any] = {
            "processed": 0,
            "archived": 0,
            "tasks_created": 0,
            "expiries_found": 0,
            "ignored": 0,
            "errors": 0,
            "rescued": 0,
            "last_error": None,
        }
        known_ids = await self.db.list_known_email_ids(max_failures=3)
        inbox_msgs = await self.gmail.fetch_recent_messages(
            "inbox", effective_days, max_results=max_results, skip_ids=known_ids
        )
        trash_msgs = await self.gmail.fetch_recent_messages(
            "trash",
            lookback_days=min(effective_days, 30) if silent else 2,
            max_results=max_results,
            skip_ids=known_ids,
        )

        for msg in [*_order_oldest_first(inbox_msgs, tz), *_order_oldest_first(trash_msgs, tz)]:
            if await self.db.is_email_processed(msg.message_id):
                continue
            if await self.db.get_email_fail_count(msg.message_id) >= 3:
                continue
            msg_doc_date = _resolve_email_doc_date(msg, doc_date, tz)

            try:
                triage = await self.ai.analyze_email(msg)
            except AIAnalysisError as exc:
                logger.warning("Skipping email %s due to AIAnalysisError: %s", msg.message_id, exc)
                await self.db.record_email_failure(msg.message_id, str(exc))
                stats["errors"] += 1
                stats["last_error"] = str(exc)
                continue

            is_trash = msg.source_box == "trash"

            # 1. Ignore noise completely
            if triage.classification == "ignore":
                await self.db.record_processed_email(
                    msg.message_id, msg.thread_id, msg.source_box, msg.sender, msg.subject,
                    triage.classification, triage.urgency, triage.summary_es, None,
                )
                if not is_trash:
                    await self.gmail.apply_label(msg.message_id, "AdminBot/Ignorado")
                stats["ignored"] += 1
                continue

            # 2. Phishing warning: leave untouched if already in Trash; alert immediately if in Inbox
            if triage.classification == "phishing_warning":
                await self.db.record_processed_email(
                    msg.message_id, msg.thread_id, msg.source_box, msg.sender, msg.subject,
                    triage.classification, triage.urgency, triage.summary_es, None,
                )
                if not is_trash and not silent:
                    await self.notify_veruska(
                        triage=triage,
                        task_id=None,
                        document_id=None,
                        rescued_from_trash=False,
                        can_reply=False,
                        is_phishing=True,
                    )
                stats["processed"] += 1
                continue

            # 3. Archive important email (info_archive_only, action_needed, appointment) to Drive
            drive_fid, drive_link = await self._archive_email_to_drive(msg, triage, msg_doc_date)
            contact_email = triage.contact_email or (msg.sender_email if msg.is_replyable else None)
            searchable = " ".join(
                filter(
                    None,
                    [
                        triage.title_es,
                        triage.sender_org,
                        triage.summary_es,
                        " ".join(triage.keywords),
                        msg.subject,
                        msg.body_text[:1500],
                    ],
                )
            )
            doc_id = await self.db.create_document(
                source="email",
                category=triage.category,
                title=triage.title_es,
                sender_org=triage.sender_org,
                doc_date=msg_doc_date,
                amount=triage.amount,
                currency=triage.currency,
                due_date=triage.due_date,
                iban_or_ref=triage.iban_or_payment_ref,
                drive_file_id=drive_fid,
                drive_link=drive_link,
                summary_es=triage.summary_es,
                searchable_text=searchable,
                gmail_thread_id=msg.thread_id,
                gmail_message_id=msg.message_id,
                rfc_message_id=msg.rfc_message_id,
                detected_language=triage.detected_language,
                contact_email=contact_email,
                expiry_date=triage.expiry_date,
            )
            stats["archived"] += 1
            if triage.expiry_date:
                stats["expiries_found"] += 1
            if not is_trash and triage.extracted_profile is not None:
                for p_key, p_val in triage.extracted_profile.to_non_empty_dict().items():
                    await self.db.set_profile_field(p_key, p_val, source_doc_id=doc_id, overwrite=False)
            await self._persist_school_data_and_notify(
                doc_id, triage, msg_doc_date, f"email:{msg.message_id}", silent=silent
            )
            await self.db.record_processed_email(
                msg.message_id, msg.thread_id, msg.source_box, msg.sender, msg.subject,
                triage.classification, triage.urgency, triage.summary_es, doc_id,
            )

            if is_trash:
                await self.gmail.recover_from_trash_to_archive(msg.message_id)
                stats["rescued"] += 1
            else:
                lbl = "AdminBot/Urgente" if triage.urgency in ("high", "critical") else "AdminBot/Archivado"
                await self.gmail.apply_label(msg.message_id, lbl)

            # info_archive_only: silent until Sunday digest (unless subscription renewal or free trial warning)
            if (
                triage.classification == "info_archive_only"
                and not triage.is_subscription_renewal
                and not triage.is_free_trial
            ):
                stats["processed"] += 1
                continue

            # Calendar sync if appointment/event present
            cal_event_id: str | None = None
            if self.calendar is not None and triage.calendar_event is not None:
                try:
                    cal_event_id = await self.calendar.create_event_if_new(
                        f"email:{msg.message_id}", triage.calendar_event
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Calendar sync failed for %s: %s", msg.message_id, exc)

            # Create tracked task
            grace_until = self._compute_grace_if_short_notice(triage, local_now)
            ha_uid: str | None = None
            if (
                self.ha is not None
                and triage.classification == "action_needed"
                and triage.urgency in ("high", "critical")
            ):
                ha_uid = await self.ha.add_urgent_todo(triage.title_es, due_date=triage.due_date)

            should_notify_now = (not silent) and (
                triage.urgency in ("high", "critical")
                or is_trash
                or is_within_quiet_daytime(local_now, self.timezone)
            )
            if triage.is_free_trial and triage.due_date:
                task_id = await self._create_free_trial_cancel_task(
                    doc_id, triage, local_now, silent=silent, needs_initial_alert=(not silent) and (not should_notify_now)
                )
                if task_id is not None:
                    stats["tasks_created"] += 1
            else:
                task_kind = "appointment" if triage.classification == "appointment" else "action"
                task_id = await self.db.create_task(
                    document_id=doc_id,
                    title_es=triage.title_es,
                    description_es=triage.action_es or triage.summary_es,
                    category=triage.category,
                    urgency=triage.urgency,
                    amount=triage.amount,
                    currency=triage.currency,
                    due_date=triage.due_date,
                    grace_until=grace_until,
                    ha_todo_uid=ha_uid,
                    calendar_event_id=cal_event_id,
                    created_at=local_now.isoformat(),
                    needs_initial_alert=(not silent) and (not should_notify_now),
                    task_kind=task_kind,
                )
                # For historical silent backfill, suppress immediate alert storm for already-overdue old bills
                if silent and triage.due_date and triage.due_date[:10] < doc_date:
                    await self.db.mark_reminder_stage_sent(task_id, "OVERDUE")
                    await self.db.mark_task_escalated(task_id, local_now.isoformat())
                stats["tasks_created"] += 1
                await self._maybe_create_appointment_prep_task(doc_id, triage, local_now)

            price_hike_pct: int | None = None
            if triage.amount is not None and (
                triage.category in _RECURRING_HIKE_CATEGORIES or triage.is_subscription_renewal
            ):
                prev_amount = await self.db.get_previous_org_amount(
                    triage.sender_org,
                    triage.currency or "EUR",
                    exclude_doc_id=doc_id,
                    category=triage.category,
                )
                price_hike_pct = compute_price_hike_pct(prev_amount, triage.amount)

            if should_notify_now:
                await self.notify_veruska(
                    triage=triage,
                    task_id=task_id,
                    document_id=doc_id,
                    rescued_from_trash=is_trash,
                    can_reply=bool(contact_email),
                    is_phishing=False,
                    calendar_added=bool(cal_event_id),
                    price_hike_pct=price_hike_pct,
                )
            stats["processed"] += 1

        if stats["tasks_created"] > 0 or silent:
            await self.refresh_dashboards()

        return stats

    async def backfill_gmail_silently(
        self, lookback_days: int, now: datetime
    ) -> dict[str, Any]:
        """Silently archive up to 90 days of Gmail history without spamming Veruska."""
        clamped_days = max(1, min(90, int(lookback_days)))
        return await self.poll_gmail_once(
            now,
            lookback_days_override=clamped_days,
            max_results=200,
            silent=True,
        )

    async def process_paper_document(
        self,
        file_bytes: bytes,
        mime_type: str,
        filename: str,
        caption: str,
        now: datetime,
    ) -> dict[str, Any]:
        tz = ZoneInfo(self.timezone)
        local_now = now.astimezone(tz)
        doc_date = local_now.date().isoformat()
        year = doc_date[:4]

        triage = await self.ai.analyze_paper_document(file_bytes, mime_type, caption=caption)
        ext = Path(filename).suffix or (mimetypes.guess_extension(mime_type) or ".jpg")
        archive_name = build_archive_filename(doc_date, triage.sender_org, triage.title_es, ext)
        drive_fid, drive_link = await self.drive.upload_bytes(
            triage.category, year, archive_name, file_bytes, mime_type
        )

        searchable = " ".join(
            filter(None, [triage.title_es, triage.sender_org, triage.summary_es, " ".join(triage.keywords), caption])
        )
        doc_id = await self.db.create_document(
            source="photo" if mime_type.startswith("image/") else "pdf",
            category=triage.category,
            title=triage.title_es,
            sender_org=triage.sender_org,
            doc_date=doc_date,
            amount=triage.amount,
            currency=triage.currency,
            due_date=triage.due_date,
            iban_or_ref=triage.iban_or_payment_ref,
            drive_file_id=drive_fid,
            drive_link=drive_link,
            summary_es=triage.summary_es,
            searchable_text=searchable,
            detected_language=triage.detected_language,
            contact_email=triage.contact_email,
            expiry_date=triage.expiry_date,
        )
        if triage.extracted_profile is not None:
            for p_key, p_val in triage.extracted_profile.to_non_empty_dict().items():
                await self.db.set_profile_field(p_key, p_val, source_doc_id=doc_id, overwrite=False)
        grades_saved = await self._persist_school_data_and_notify(
            doc_id, triage, doc_date, f"paper:{doc_id}", silent=False
        )

        price_hike_pct: int | None = None
        if triage.amount is not None and (
            triage.category in _RECURRING_HIKE_CATEGORIES or triage.is_subscription_renewal
        ):
            prev_amount = await self.db.get_previous_org_amount(
                triage.sender_org,
                triage.currency or "EUR",
                exclude_doc_id=doc_id,
                category=triage.category,
            )
            price_hike_pct = compute_price_hike_pct(prev_amount, triage.amount)

        cal_event_id: str | None = None
        if self.calendar is not None and triage.calendar_event is not None:
            try:
                cal_event_id = await self.calendar.create_event_if_new(
                    f"paper:{doc_id}", triage.calendar_event
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Calendar sync failed for paper doc %s: %s", doc_id, exc)

        task_id: int | None = None
        if triage.is_free_trial and triage.due_date:
            task_id = await self._create_free_trial_cancel_task(doc_id, triage, local_now)
            await self.refresh_dashboards()
        elif triage.classification in ("action_needed", "appointment") or triage.due_date:
            grace_until = self._compute_grace_if_short_notice(triage, local_now)
            ha_uid: str | None = None
            if (
                self.ha is not None
                and triage.classification == "action_needed"
                and triage.urgency in ("high", "critical")
            ):
                ha_uid = await self.ha.add_urgent_todo(triage.title_es, due_date=triage.due_date)
            task_id = await self.db.create_task(
                document_id=doc_id,
                title_es=triage.title_es,
                description_es=triage.action_es or triage.summary_es,
                category=triage.category,
                urgency=triage.urgency,
                amount=triage.amount,
                currency=triage.currency,
                due_date=triage.due_date,
                grace_until=grace_until,
                ha_todo_uid=ha_uid,
                calendar_event_id=cal_event_id,
                created_at=local_now.isoformat(),
                task_kind="appointment" if triage.classification == "appointment" else "action",
            )
            await self._maybe_create_appointment_prep_task(doc_id, triage, local_now)
            await self.refresh_dashboards()

        return {
            "triage": triage,
            "document_id": doc_id,
            "task_id": task_id,
            "calendar_added": bool(cal_event_id),
            "can_reply": bool(triage.contact_email),
            "price_hike_pct": price_hike_pct,
            "grades_saved": grades_saved,
        }
