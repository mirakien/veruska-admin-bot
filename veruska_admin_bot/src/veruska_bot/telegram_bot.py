from __future__ import annotations

import asyncio
import html
import inspect
import io
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from veruska_bot.ai_engine import AIAnalysisError, AIEngine
from veruska_bot.barcelona_guide import lookup_barcelona_guide
from veruska_bot.config import Settings
from veruska_bot.db import Database
from veruska_bot.drive_archiver import DriveArchiver
from veruska_bot.gmail_service import GmailService
from veruska_bot.ha_bridge import HomeAssistantBridge
from veruska_bot.models import TriageResult

logger = logging.getLogger(__name__)

_SCHOOL_RE = re.compile(
    r"(?<!\w)(?:escola|escuela|colegio|col·legi|aythana|ampa|afa|menjador|maestra|tutora)(?!\w)",
    re.IGNORECASE,
)
_CATALAN_INST_RE = re.compile(
    r"(?<!\w)(?:ajuntament|generalitat|gencat|catalunya|pagament)(?!\w)",
    re.IGNORECASE,
)
_ATTACH_HINT_RE = re.compile(
    r"(?<!\w)(?:nie|tie|pasaporte|padr[oó]n|empadronamiento|catsalut|tsi|seguro|n[oó]mina|factura|contrato)(?!\w)",
    re.IGNORECASE,
)
_EMAIL_ADDR_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def build_veruska_task_keyboard(task_id: int, can_reply: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("✅ Ya está hecho", callback_data=f"done:{task_id}"),
            InlineKeyboardButton("⏰ En 3 días", callback_data=f"snooze:{task_id}"),
        ],
        [
            InlineKeyboardButton("🔊 Escuchar", callback_data=f"tts:{task_id}"),
            InlineKeyboardButton("❓ Explícame mejor", callback_data=f"explain:{task_id}"),
        ],
        [
            InlineKeyboardButton(
                "✍️ Responder" if can_reply else "✍️ Preparar texto",
                callback_data=f"reply:{task_id}",
            ),
            InlineKeyboardButton("📩 Pasar a Karim", callback_data=f"karim:{task_id}"),
        ],
    ]
    return InlineKeyboardMarkup(rows)


def build_pending_item_keyboard(task_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Pagado / Hecho", callback_data=f"done:{task_id}"),
                InlineKeyboardButton("🔊 Escuchar", callback_data=f"tts:{task_id}"),
                InlineKeyboardButton("📩 Karim", callback_data=f"karim:{task_id}"),
            ]
        ]
    )


def build_phishing_keyboard(alert_id: str = "0") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🗑️ Ignorar (es estafa)", callback_data=f"scam_ign:{alert_id}"),
                InlineKeyboardButton("📩 Que lo revise Karim", callback_data=f"scam_karim:{alert_id}"),
            ]
        ]
    )


def build_draft_keyboard(draft_id: int, has_email: bool) -> InlineKeyboardMarkup:
    if has_email:
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("📤 Enviar email", callback_data=f"send:{draft_id}"),
                    InlineKeyboardButton("📝 Guardar borrador", callback_data=f"draft:{draft_id}"),
                ],
                [
                    InlineKeyboardButton("✏️ Cambiar algo", callback_data=f"edit:{draft_id}"),
                    InlineKeyboardButton("❌ Cancelar", callback_data=f"cancel:{draft_id}"),
                ],
            ]
        )
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📧 Poner email destinatario", callback_data=f"set_to:{draft_id}"),
            ],
            [
                InlineKeyboardButton("✏️ Cambiar algo", callback_data=f"edit:{draft_id}"),
                InlineKeyboardButton("❌ Cerrar", callback_data=f"cancel:{draft_id}"),
            ],
        ]
    )


def build_followup_keyboard(draft_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔁 Relanzar email", callback_data=f"fup_retry:{draft_id}"),
                InlineKeyboardButton("✅ Ya respondieron", callback_data=f"fup_done:{draft_id}"),
            ]
        ]
    )


TUTORIAL_PAGES: dict[str, str] = {
    "home": (
        "📖 <b>¡Hola Veruska! Guía súper fácil</b>\n\n"
        "No tienes que recordar nada de memoria.\n"
        "Toca cualquier botón de abajo para ver qué puedo hacer por ti 👇\n\n"
        "💡 <i>También puedes pulsar <b>🔊 Escuchar guía</b> si prefieres que te lo cuente por voz.</i>"
    ),
    "pagos": (
        "💰 <b>1. Facturas, Pagos y Gastos</b>\n\n"
        "✨ <b>Lo que hago solo:</b>\n"
        "• Guardo tus facturas en Google Drive (¡aunque borres el correo!).\n"
        "• Te aviso antes de cada fecha límite y si una factura sube mucho.\n\n"
        "👉 <b>Qué puedes pedirme:</b>\n"
        "• /pendientes — Ver qué falta por pagar y copiar el IBAN en 1 toque\n"
        "• /gastos — Ver cuánto llevas gastado este mes\n"
        "• O pregúntame: <i>«¿Cuál es mi próxima factura?»</i>"
    ),
    "colegio": (
        "🎒 <b>2. Colegio y Notas (Esemtia)</b>\n\n"
        "✨ <b>Lo que hago por tus hijas:</b>\n"
        "• Traduzco los avisos en catalán a español súper claro.\n"
        "• Guardo notas, exámenes, deberes y ausencias por separado.\n\n"
        "👉 <b>Qué puedes hacer:</b>\n"
        "• /notas — Ver los boletines con estrellas y avisos\n"
        "• /colegio — Próximos exámenes, deberes y mensajes\n"
        "• Envíame una 📸 <b>captura o PDF</b> de Esemtia y lo guardo todo\n"
        "• Dime por voz: <i>«Escribe al colegio que hoy no puede ir»</i> (lo redacto en catalán)"
    ),
    "fotos": (
        "📸 <b>3. Fotos, Cartas y Notas de Voz</b>\n\n"
        "✨ <b>Sin leer textos largos:</b>\n"
        "• Saca una 📸 <b>foto</b> a cualquier carta de papel (banco, médico, Ayuntamiento, NIE) y te digo en 3 líneas qué es.\n"
        "• Mándame una 🎤 <b>nota de voz</b> y te respondo por escrito y por audio.\n\n"
        "👉 <b>Buscar un papel guardado:</b>\n"
        "• /buscar seguro (o escribe: <i>«envíame mi contrato»</i>)"
    ),
    "correos": (
        "✉️ <b>4. Escribir Correos y Tus Datos</b>\n\n"
        "✨ <b>Redacto correos formales por ti:</b>\n"
        "• Dime: <i>«Escribe a CaixaBank y adjunta mi NIE»</i>.\n"
        "• Te enseño el borrador y <b>no envío nada</b> sin que pulses <b>📤 Enviar email</b>.\n"
        "• Si no contestan en 5 días, te aviso para relanzarlo.\n\n"
        "👉 <b>Tus datos y ayuda:</b>\n"
        "• /perfil — Copiar tu NIE, CatSalut o teléfono en 1 toque\n"
        "• Botón <b>📩 Pasar a Karim</b> — Le manda el tema con el documento"
    ),
}

TUTORIAL_AUDIO_SCRIPT = (
    "Hola Veruska, soy tu asistente administrativo. "
    "No tienes que preocuparte ni leer textos largos. "
    "Yo vigilo tu correo y guardo todas tus facturas y cartas en tu Google Drive, incluso si las borras, "
    "y te traduzco todo del catalán a español sencillo. "
    "Puedes mandarme una foto de cualquier carta en papel o del boletín del colegio, "
    "enviarme una nota de voz para preguntarme qué tienes pendiente o pedirme que escriba un correo formal "
    "al banco o al colegio. "
    "Y abajo a la izquierda en el botón Menú tienes accesos rápidos para ver tus pendientes, notas, colegio y gastos."
)


def build_tutorial_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("💰 Facturas y Pagos", callback_data="tut:pagos"),
                InlineKeyboardButton("🎒 Colegio y Notas", callback_data="tut:colegio"),
            ],
            [
                InlineKeyboardButton("📸 Fotos y Voz", callback_data="tut:fotos"),
                InlineKeyboardButton("✉️ Correos y Datos", callback_data="tut:correos"),
            ],
            [
                InlineKeyboardButton("🔊 Escuchar guía por voz", callback_data="tut:audio"),
            ],
        ]
    )


def build_karim_escalation_keyboard(
    task_id: int, document_id: int | None
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("✅ Je m'en occupe", callback_data=f"k_take:{task_id}"),
            InlineKeyboardButton("⏰ Relancer Veruska demain", callback_data=f"k_remind:{task_id}"),
        ]
    ]
    if document_id is not None:
        rows.append([InlineKeyboardButton("📄 Voir le document", callback_data=f"k_doc:{document_id}")])
    return InlineKeyboardMarkup(rows)


def format_veruska_card(
    triage: TriageResult,
    rescued_from_trash: bool = False,
    calendar_added: bool = False,
    is_phishing: bool = False,
    price_hike_pct: int | None = None,
) -> str:
    esc = html.escape
    if is_phishing:
        reasons = "\n".join(f"• {esc(r)}" for r in triage.phishing_reasons[:3]) or "• Correo sospechoso"
        return (
            f"🚨 <b>POSIBLE ESTAFA — {esc(triage.sender_org)}</b>\n\n"
            f"💬 {esc(triage.summary_es)}\n"
            f"⚠️ Por qué parece falso:\n{reasons}\n\n"
            "👉 No hagas clic en ningún enlace ni pongas tus datos."
        )

    lines: list[str] = []
    if rescued_from_trash:
        lines.append("♻️ Vi que borraste este correo, pero parece importante y lo guardé por si acaso.\n")

    if triage.urgency == "critical":
        icon = "🚨"
    elif triage.urgency == "high":
        icon = "⚠️"
    elif triage.classification == "appointment":
        icon = "📅"
    elif triage.is_subscription_renewal:
        icon = "🔔"
    else:
        icon = "📄"

    lines.append(f"{icon} <b>{esc(triage.title_es)}</b>")
    lines.append(f"🏢 {esc(triage.sender_org)}")
    lines.append("")
    lines.append(f"💬 {esc(triage.summary_es)}")
    if triage.action_es:
        lines.append(f"👉 {esc(triage.action_es)}")

    details: list[str] = []
    if triage.amount is not None:
        details.append(f"💰 <b>{triage.amount:.2f} {esc(triage.currency or 'EUR')}</b>")
    if price_hike_pct is not None:
        details.append(f"📈 <b>¡Ojo! Subió un +{price_hike_pct}% respecto a tu recibo anterior</b>")
    if triage.due_date:
        details.append(f"⏳ Antes del <b>{esc(triage.due_date)}</b>")
    if triage.expiry_date:
        details.append(f"🪪 Caduca / renueva el <b>{esc(triage.expiry_date)}</b> (te avisaré antes)")
    if details:
        lines.append("")
        lines.extend(details)

    if triage.iban_or_payment_ref:
        lines.append(f"🏦 Ref / IBAN (toca para copiar): <code>{esc(triage.iban_or_payment_ref)}</code>")
    if calendar_added:
        lines.append("📆 Añadido a tu Google Calendar + recordatorio el día anterior")

    guide = lookup_barcelona_guide(triage.sender_org, f"{triage.title_es} {triage.summary_es}")
    if guide:
        papers = ", ".join(esc(p) for p in guide.checklist[:3])
        lines.append("")
        lines.append(f"🏛️ <b>Guía {esc(guide.name)}</b>")
        lines.append(f"📋 Papeles útiles: {papers}")
        lines.append(f"🔗 Web oficial: {esc(guide.official_url)}")

    lines.append("")
    lines.append(f"📁 Guardado en Drive ({esc(triage.category)})")
    return "\n".join(lines)


def _format_task_block(
    task: dict[str, Any],
    today: date,
    iban_or_ref: str | None = None,
    as_html: bool = False,
) -> str:
    due_str = task.get("due_date")
    is_overdue = False
    if due_str:
        try:
            is_overdue = date.fromisoformat(str(due_str)[:10]) < today
        except ValueError:
            is_overdue = False

    if is_overdue or task.get("urgency") == "critical":
        badge = "🔴"
    elif task.get("urgency") == "high":
        badge = "⚠️"
    else:
        badge = "📄"

    title = html.escape(str(task["title_es"])) if as_html else str(task["title_es"])
    block = [f"{badge} <b>{title}</b>\n" if as_html else f"{badge} {title}\n"]
    if task.get("amount") is not None:
        amt = f"{task['amount']:.2f} {task.get('currency') or 'EUR'}"
        block.append(f"💰 {html.escape(amt)}" if as_html else f"💰 {amt}")
    if due_str:
        suffix = " (¡vencida!)" if is_overdue else ""
        block.append(f"⏳ Fecha límite: {html.escape(str(due_str))}{suffix}" if as_html else f"⏳ Fecha límite: {due_str}{suffix}")
    else:
        block.append("⏳ Sin fecha límite")
    if iban_or_ref:
        if as_html:
            block.append(f"🏦 IBAN / Ref (toca para copiar): <code>{html.escape(iban_or_ref)}</code>")
        else:
            block.append(f"🏦 IBAN / Ref: {iban_or_ref}")
    return "\n".join(block)


class TelegramAssistant:
    """Handles Veruska's Spanish UX and Karim's discreet French safety-net UX."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        gmail: GmailService | None,
        drive: DriveArchiver | None,
        ai: AIEngine,
        ha: HomeAssistantBridge | None,
        orchestrator: Any,
    ) -> None:
        self.settings = settings
        self.db = db
        self.gmail = gmail
        self.drive = drive
        self.ai = ai
        self.ha = ha
        self.orchestrator = orchestrator
        # Pending interactive reply/edit context per user_id
        self._pending_reply_task: dict[int, int] = {}
        self._pending_edit_draft: dict[int, int] = {}
        self._pending_manual_email_draft: dict[int, int] = {}
        self._scan_lock = asyncio.Lock()
        self._bot_ref: Any = None

    def bind_bot(self, bot: Any) -> None:
        self._bot_ref = bot

    def _is_authorized(self, update: Update) -> int | None:
        user = update.effective_user
        if user is None or not self.settings.is_authorized_user(user.id):
            return None
        return user.id

    def register_handlers(self, app: Application) -> None:
        self.bind_bot(app.bot)
        app.add_handler(CommandHandler(["start", "ayuda"], self.cmd_help))
        app.add_handler(CommandHandler(["tutorial", "guia", "como", "menu"], self.cmd_tutorial))
        app.add_handler(CommandHandler(["pendientes", "facturas", "tareas"], self.cmd_pendientes))
        app.add_handler(CommandHandler("buscar", self.cmd_buscar))
        app.add_handler(CommandHandler("resumen", self.cmd_resumen))
        app.add_handler(CommandHandler(["status", "estado", "statut"], self.cmd_status))
        app.add_handler(CommandHandler(["perfil", "datos"], self.cmd_perfil))
        app.add_handler(CommandHandler(["gastos", "depenses"], self.cmd_gastos))
        app.add_handler(CommandHandler(["notas", "notes", "boletin"], self.cmd_notas))
        app.add_handler(CommandHandler(["colegio", "escola", "esemtia", "aythana"], self.cmd_colegio))
        app.add_handler(CommandHandler("scan", self.cmd_scan))
        app.add_handler(CallbackQueryHandler(self.handle_callback))
        app.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, self.handle_media))
        app.add_handler(MessageHandler(filters.VOICE, self.handle_voice))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_text))

    @staticmethod
    async def register_bot_commands(bot: Any) -> None:
        """Populate Telegram's native Menu button so Veruska never needs to memorize commands."""
        commands = [
            BotCommand("tutorial", "📖 Guía fácil: qué puedo hacer por ti"),
            BotCommand("pendientes", "📌 Facturas y tareas pendientes"),
            BotCommand("notas", "🎓 Notas del colegio (Esemtia)"),
            BotCommand("colegio", "🎒 Exámenes, deberes y avisos"),
            BotCommand("gastos", "💸 Resumen de gastos del mes"),
            BotCommand("perfil", "🪪 Mis datos (NIE, CatSalut...)"),
            BotCommand("buscar", "🔍 Buscar un documento guardado"),
            BotCommand("resumen", "🌙 Resumen de la semana"),
            BotCommand("status", "🤖 Estado del asistente"),
        ]
        try:
            await bot.set_my_commands(commands)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed setting Telegram bot command menu: %s", exc)

    # --- Outbound notification hooks called by Orchestrator & Scheduler ---

    async def send_veruska_new_item(
        self,
        triage: TriageResult,
        task_id: int | None,
        document_id: int | None,
        rescued_from_trash: bool = False,
        can_reply: bool = False,
        is_phishing: bool = False,
        calendar_added: bool = False,
        price_hike_pct: int | None = None,
    ) -> None:
        if not self._bot_ref:
            return
        text = format_veruska_card(
            triage,
            rescued_from_trash=rescued_from_trash,
            calendar_added=calendar_added,
            is_phishing=is_phishing,
            price_hike_pct=price_hike_pct,
        )
        if is_phishing:
            kb = build_phishing_keyboard("0")
        elif task_id is not None:
            kb = build_veruska_task_keyboard(task_id, can_reply=can_reply)
        else:
            kb = None
        await self._bot_ref.send_message(
            chat_id=self.settings.veruska_telegram_id,
            text=text,
            parse_mode="HTML",
            reply_markup=kb,
        )

    async def send_veruska_morning_brief(self, items: list[dict[str, Any]], today_iso: str) -> None:
        if not self._bot_ref or not items:
            return
        today = date.fromisoformat(today_iso[:10])
        blocks = [_format_task_block(t, today, as_html=True) for t in items[:5]]
        text = (
            "☀️ <b>¡Buenos días Veruska!</b>\n"
            f"Hoy tienes {len(items)} cosa(s) importante(s):\n\n"
            + "\n\n".join(blocks)
            + "\n\n✨ ¡Que tengas un gran día!"
        )
        await self._bot_ref.send_message(
            chat_id=self.settings.veruska_telegram_id,
            text=text,
            parse_mode="HTML",
        )

    async def send_veruska_expiry_alert(self, doc: dict[str, Any], stage: str, days_left: int) -> None:
        if not self._bot_ref:
            return
        icon = "🚨" if days_left <= 7 else "🪪"
        when = "¡Ya ha caducado!" if days_left < 0 else f"Caduca en {days_left} días ({doc['expiry_date']})"
        text = (
            f"{icon} <b>Aviso de caducidad / renovación</b>\n\n"
            f"📄 <b>{html.escape(str(doc['title']))}</b>\n"
            f"🏢 {html.escape(str(doc['sender_org']))}\n"
            f"⏳ {html.escape(when)}\n\n"
            "👉 Si necesitas ayuda para renovarlo o cancelarlo, dímelo o pásaselo a Karim."
        )
        await self._bot_ref.send_message(
            chat_id=self.settings.veruska_telegram_id,
            text=text,
            parse_mode="HTML",
        )

    async def send_veruska_email_followup(self, draft: dict[str, Any]) -> None:
        if not self._bot_ref:
            return
        to_email = html.escape(str(draft.get("to_email") or ""))
        subject = html.escape(str(draft.get("subject") or ""))
        text = (
            "📬 <b>¿Te han contestado?</b>\n\n"
            f"Hace 5 días laborables escribiste a <code>{to_email}</code>\n"
            f"📌 <b>{subject}</b>\n\n"
            "👉 Aún no ha llegado respuesta. ¿Quieres que les envíe un recordatorio educado?"
        )
        await self._bot_ref.send_message(
            chat_id=self.settings.veruska_telegram_id,
            text=text,
            parse_mode="HTML",
            reply_markup=build_followup_keyboard(int(draft["id"])),
        )

    async def send_veruska_reminder(self, task: dict[str, Any], stage: str) -> None:
        if not self._bot_ref:
            return
        prefix_map = {
            "INITIAL_ALERT": "📬 Correo llegado anoche (archivado en tu Drive)",
            "D-7": "🗓️ Recordatorio suave (queda 1 semana)",
            "D-3": "⏰ Recordatorio (quedan 3 días)",
            "D-1": "⚠️ Recordatorio importante (vence mañana)",
            "D0": "🚨 Vence HOY",
            "OVERDUE": "🔴 Fecha límite pasada",
            "SNOOZE_WAKEUP": "⏰ Me pediste que te lo recordara hoy",
            "UNDATED-3D": "📌 Recordatorio pendiente",
        }
        prefix = prefix_map.get(stage, "⏰ Recordatorio")
        due_str = f"\n⏳ Fecha límite: {task['due_date']}" if task.get("due_date") else ""
        amt_str = f"\n💰 Importe: {task['amount']:.2f} {task.get('currency') or 'EUR'}" if task.get("amount") is not None else ""
        text = f"{prefix}\n\n📄 {task['title_es']}\n💬 {task['description_es']}{amt_str}{due_str}"
        doc = await self.db.get_document(int(task["document_id"])) if task.get("document_id") else None
        can_reply = bool(doc and doc.get("contact_email"))
        await self._bot_ref.send_message(
            chat_id=self.settings.veruska_telegram_id,
            text=text,
            reply_markup=build_veruska_task_keyboard(int(task["id"]), can_reply=can_reply),
        )

    async def send_karim_alert(
        self,
        task: dict[str, Any] | None,
        reason: str,
        error_detail: str | None = None,
        bot_override: Any = None,
    ) -> None:
        bot = bot_override or self._bot_ref
        if not bot:
            return
        if reason == "health_watchdog":
            await bot.send_message(
                chat_id=self.settings.karim_telegram_id,
                text=(
                    "⚠️ Alerte santé du bot administratif Veruska\n\n"
                    f"Problème détecté : {error_detail}\n"
                    "Si le token Google a expiré, relancez `scripts/authorize_google.py`, "
                    "mettez à jour `/addon_configs/local_veruska_admin_bot/google_token.json` et redémarrez l'add-on."
                ),
            )
            return

        if task is None:
            return

        try:
            summary_fr = await self.ai.translate_alert_for_karim(
                title_es=str(task["title_es"]),
                summary_es=str(task["description_es"]),
                action_es=str(task["description_es"]),
                due_date=task.get("due_date"),
                amount=task.get("amount"),
                currency=task.get("currency"),
            )
        except AIAnalysisError:
            summary_fr = f"{task['title_es']} — {task['description_es']}"

        header = (
            "📩 Veruska vous a transféré ce dossier"
            if reason == "veruska_handoff"
            else "🚨 Filet de sécurité — Échéance urgente sans réponse"
        )
        due_line = f"\n⏳ Échéance : {task['due_date']}" if task.get("due_date") else ""
        amt_line = f"\n💰 Montant : {task['amount']:.2f} {task.get('currency') or 'EUR'}" if task.get("amount") is not None else ""
        doc_id = int(task["document_id"]) if task.get("document_id") else None

        await bot.send_message(
            chat_id=self.settings.karim_telegram_id,
            text=f"{header}\n\n{summary_fr}{amt_line}{due_line}",
            reply_markup=build_karim_escalation_keyboard(int(task["id"]), doc_id),
        )

        # On explicit handoff, attach the original PDF/photo immediately so Karim has everything in one glance
        if reason == "veruska_handoff" and doc_id is not None:
            await self._send_document_attachment(bot, self.settings.karim_telegram_id, doc_id)

    async def send_karim_school_alert(
        self,
        title_es: str,
        summary_es: str,
        failing_grades: list[Any],
        absences: list[Any],
    ) -> None:
        if not self._bot_ref or not self.settings.karim_telegram_id or (not failing_grades and not absences):
            return
        lines = [f"🎒 <b>Suivi École Aythana (Esemtia)</b>\n\n📄 <b>{html.escape(title_es[:140])}</b>"]
        if absences:
            lines.append("\n🚨 <b>Absence(s) signalée(s) :</b>")
            for ab in absences[:5]:
                when = f" ({html.escape(str(ab.event_date))})" if ab.event_date else ""
                lines.append(f"• {html.escape(str(ab.title_es)[:140])}{when}")
        if failing_grades:
            lines.append("\n⚠️ <b>Note(s) à surveiller :</b>")
            for g in failing_grades[:8]:
                stu = f"[{html.escape(str(g.student_name)[:40])}] " if getattr(g, "student_name", "") else ""
                cmt = f" — <i>{html.escape(str(g.comment_es)[:180])}</i>" if g.comment_es else ""
                lines.append(
                    f"• {stu}<b>{html.escape(str(g.subject)[:80])}</b> : {html.escape(str(g.grade_text)[:40])}{cmt}"
                )
        lines.append("\n👉 Commande complète : /notas · /colegio")
        await self._send_html_chunked(
            lambda chunk: self._bot_ref.send_message(
                chat_id=self.settings.karim_telegram_id, text=chunk, parse_mode="HTML"
            ),
            lines,
        )

    async def send_veruska_weekly_digest(self, weekly: dict[str, Any]) -> None:
        if not self._bot_ref:
            return
        active = weekly.get("active_tasks") or []
        archived = int(weekly.get("archived_count") or 0)
        today = datetime.now(ZoneInfo(self.settings.timezone)).date()
        if active:
            items = "\n\n".join(_format_task_block(t, today) for t in active[:10])
        else:
            items = "✨ ¡Todo al día! No tienes nada pendiente."
        text = (
            "🌙 Resumen tranquilo del domingo\n\n"
            f"📁 Guardados en tu Drive esta semana: {archived}\n\n"
            f"📌 Tus pendientes:\n\n{items}"
        )
        await self._bot_ref.send_message(chat_id=self.settings.veruska_telegram_id, text=text)

    async def send_karim_weekly_digest(self, weekly: dict[str, Any]) -> None:
        if not self._bot_ref:
            return
        urgent = weekly.get("urgent_tasks") or []
        archived = int(weekly.get("archived_count") or 0)
        if urgent:
            items = "\n".join(
                f"• {t['title_es']}" + (f" (échéance {t['due_date']})" if t.get("due_date") else "")
                for t in urgent[:10]
            )
            urgent_block = f"⚠️ Urgences encore ouvertes ({len(urgent)}) :\n{items}"
        else:
            urgent_block = "✅ Aucune urgence en attente."
        text = (
            "📊 Récap hebdo — Assistant Veruska\n\n"
            f"📁 {archived} document(s) archivés cette semaine.\n"
            f"{urgent_block}"
        )
        await self._bot_ref.send_message(chat_id=self.settings.karim_telegram_id, text=text)

    async def _send_document_attachment(self, bot: Any, chat_id: int, doc_id: int) -> bool:
        if self.drive is None:
            return False
        doc = await self.db.get_document(doc_id)
        if not doc or not doc.get("drive_file_id"):
            return False
        try:
            content, fname, _ = await self.drive.download_bytes(str(doc["drive_file_id"]))
            bio = io.BytesIO(content)
            bio.name = fname
            await bot.send_document(chat_id=chat_id, document=bio, filename=fname, caption=f"📄 {doc['title']}")
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed sending Drive doc %s to %s: %s", doc_id, chat_id, exc)
            return False

    # --- Commands ---

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        if uid == self.settings.karim_telegram_id:
            await update.message.reply_text(
                "👋 Mode filet de sécurité actif pour Karim.\n\n"
                "Commandes utiles :\n"
                "• /status — Santé du bot & Gmail\n"
                "• /scan 30 — Rattrapage silencieux (1 à 90 jours)\n"
                "• /notas · /colegio — Suivi école (Esemtia)\n"
                "• /gastos — Dépenses du mois\n"
                "• /tutorial — Voir le tutoriel interactif de Veruska"
            )
            return
        await update.message.reply_text(
            TUTORIAL_PAGES["home"],
            parse_mode="HTML",
            reply_markup=build_tutorial_keyboard(),
        )

    async def cmd_tutorial(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        await update.message.reply_text(
            TUTORIAL_PAGES["home"],
            parse_mode="HTML",
            reply_markup=build_tutorial_keyboard(),
        )

    async def cmd_pendientes(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        tasks = await self.db.list_active_tasks()
        if not tasks:
            await update.message.reply_text("✨ ¡Todo al día! No tienes nada pendiente.")
            return
        today = datetime.now(ZoneInfo(self.settings.timezone)).date()
        await update.message.reply_text(f"📌 Tienes {len(tasks)} asunto(s) pendiente(s):")
        for task in tasks[:8]:
            doc = await self.db.get_document(int(task["document_id"])) if task.get("document_id") else None
            iban = doc.get("iban_or_ref") if doc else None
            card = _format_task_block(task, today, iban_or_ref=iban, as_html=True)
            await update.message.reply_text(
                card,
                parse_mode="HTML",
                reply_markup=build_pending_item_keyboard(int(task["id"])),
            )
        if len(tasks) > 8:
            extra = "\n".join(f"• {t['title_es']}" for t in tasks[8:15])
            await update.message.reply_text(f"➕ Otros pendientes:\n\n{extra}")

    async def cmd_buscar(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        query = " ".join(context.args or []).strip()
        if not query:
            await update.message.reply_text("Dime qué documento quieres buscar, por ejemplo: /buscar seguro")
            return
        await self._search_and_send_docs(update.message, context.bot, uid, query)

    async def cmd_resumen(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        since = (datetime.now(ZoneInfo(self.settings.timezone)) - timedelta(days=7)).isoformat()
        weekly = await self.db.get_weekly_stats(since)
        if uid == self.settings.karim_telegram_id:
            await self.send_karim_weekly_digest(weekly)
        else:
            await self.send_veruska_weekly_digest(weekly)

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        last_ok = await self.db.get_state("last_healthy_poll") or "Pas encore effectué"
        err_since = await self.db.get_state("poll_error_since") or ""
        tasks = await self.db.list_active_tasks()
        urgent_cnt = sum(1 for t in tasks if t["urgency"] in ("high", "critical"))
        health = "🟢 OK" if not err_since else f"🔴 En erreur depuis {err_since}"
        await update.message.reply_text(
            f"🤖 Statut Assistant Veruska\n\n"
            f"• Santé Google/Gmail : {health}\n"
            f"• Dernier scan réussi : {last_ok}\n"
            f"• Tâches actives : {len(tasks)} (dont {urgent_cnt} urgente(s))\n"
            f"• Rattrapage historique : /scan 30 (ou jusqu'à /scan 90)"
        )

    async def cmd_perfil(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        from veruska_bot.models import PROFILE_FIELDS

        args = list(context.args or [])
        if len(args) >= 2 and args[0].lower() in ("borrar", "eliminar", "delete"):
            key = args[1].strip().lower()
            deleted = await self.db.delete_profile_field(key)
            if deleted:
                await update.message.reply_text(f"🗑️ Dato <code>{html.escape(key)}</code> borrado de tu perfil local.", parse_mode="HTML")
            else:
                await update.message.reply_text(f"No encontré el dato «{key}» en tu perfil.")
            return

        if len(args) >= 2:
            key = args[0].strip().lower()
            val = " ".join(args[1:]).strip()
            if key not in PROFILE_FIELDS:
                valid = ", ".join(sorted(PROFILE_FIELDS.keys()))
                await update.message.reply_text(
                    f"Campo no reconocido: <code>{html.escape(key)}</code>\n\n"
                    f"Campos válidos: <code>{valid}</code>",
                    parse_mode="HTML",
                )
                return
            await self.db.set_profile_field(key, val, overwrite=True)
            label = PROFILE_FIELDS[key]
            await update.message.reply_text(
                f"✅ <b>{html.escape(label)}</b> guardado (solo en tu casa):\n<code>{html.escape(val)}</code>",
                parse_mode="HTML",
            )
            return

        prof = await self.db.get_profile()
        if not prof:
            await update.message.reply_text(
                "🪪 <b>Tu perfil local está vacío</b>\n\n"
                "Envíame una 📸 foto de tu NIE, padrón o tarjeta CatSalut y lo guardaré solo en tu casa.\n\n"
                "También puedes añadirlo así:\n"
                "<code>/perfil nie Y1234567X</code>\n"
                "<code>/perfil phone +34 600 000 000</code>",
                parse_mode="HTML",
            )
            return

        lines = ["🪪 <b>Tus datos guardados</b> <i>(toca para copiar)</i>\n"]
        for key, label in PROFILE_FIELDS.items():
            if key in prof:
                lines.append(f"• <b>{html.escape(label)}</b>: <code>{html.escape(prof[key])}</code>")
        lines.append("\n✏️ Cambiar: <code>/perfil campo valor</code>\n🗑️ Borrar: <code>/perfil borrar campo</code>")
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")

    async def cmd_gastos(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        today = datetime.now(ZoneInfo(self.settings.timezone)).date()
        cur_ym = today.strftime("%Y-%m")
        prev_first = today.replace(day=1) - timedelta(days=1)
        prev_ym = prev_first.strftime("%Y-%m")

        cur = await self.db.get_monthly_spending(cur_ym)
        prev = await self.db.get_monthly_spending(prev_ym)
        lines = [
            f"💸 <b>Resumen de gastos ({cur_ym})</b>\n",
            f"💰 <b>Total este mes:</b> {cur['total_eur']:.2f} EUR",
            f"📅 Mes anterior ({prev_ym}): {prev['total_eur']:.2f} EUR",
        ]
        if cur["by_category"]:
            lines.append("\n📂 <b>Por categoría:</b>")
            for cat, amt in cur["by_category"][:6]:
                pretty_cat = cat.split("_", 1)[1].replace("_", " ") if "_" in cat else cat
                lines.append(f"• {html.escape(pretty_cat)}: <b>{amt:.2f} EUR</b>")
        if cur["items"]:
            lines.append("\n🧾 <b>Principales recibos:</b>")
            for item in cur["items"][:5]:
                lines.append(
                    f"• {html.escape(str(item['sender_org']))} — {float(item['amount']):.2f} EUR"
                )
        else:
            lines.append("\n✨ Aún no hay facturas registradas este mes.")
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")

    @staticmethod
    async def _send_html_chunked(send_fn: Any, lines: list[str], max_len: int = 3900) -> None:
        chunk: list[str] = []
        chunk_len = 0
        for line in lines:
            add_len = len(line) + (1 if chunk else 0)
            if chunk and chunk_len + add_len > max_len:
                await send_fn("\n".join(chunk))
                chunk = [line]
                chunk_len = len(line)
            else:
                chunk.append(line)
                chunk_len += add_len
        if chunk:
            await send_fn("\n".join(chunk))

    @staticmethod
    def _grade_badge(row: dict[str, Any]) -> str:
        if row.get("is_below_average"):
            return "⚠️"
        num = row.get("grade_numeric")
        scale_max = row.get("scale_max")
        if num is not None:
            if scale_max == 4:
                return "🌟" if float(num) >= 3.0 else "✅"
            if float(num) >= 8.0:
                return "🌟"
        txt = str(row.get("grade_text") or "").upper()
        if re.search(r"(?<!\w)(?:AE|AN)(?!\w)|EXCEL|NOTABLE|SOBRESAL", txt):
            return "🌟"
        return "✅"

    async def cmd_notas(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        rows = await self.db.list_school_grades()
        if not rows:
            await update.message.reply_text(
                "🎓 <b>Notas escolares (Esemtia)</b>\n\n"
                "Todavía no tengo boletines guardados.\n\n"
                "👉 Envíame una 📸 captura o el PDF del boletín de Esemtia y guardaré todas las materias por alumna automáticamente.",
                parse_mode="HTML",
            )
            return
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for r in rows[:60]:
            student = str(r.get("student_name") or "").strip()
            term = str(r.get("term") or "Evaluación general").strip() or "Evaluación general"
            grouped.setdefault((student, term), []).append(r)

        lines = ["🎓 <b>Notas escolares (Esemtia)</b>"]
        for (student, term), items in grouped.items():
            hdr = f"{html.escape(student)} — {html.escape(term)}" if student else html.escape(term)
            lines.append(f"\n📘 <b>{hdr}</b>")
            for r in items:
                badge = self._grade_badge(r)
                subj = html.escape(str(r["subject"])[:80])
                grade = html.escape(str(r["grade_text"])[:40])
                abs_pct = r.get("absenteeism_pct")
                abs_str = f" · ⏱️ {float(abs_pct):.0f}% abs." if abs_pct is not None and float(abs_pct) >= 5.0 else ""
                lines.append(f"{badge} <b>{subj}</b>: {grade}{abs_str}")
                if r.get("comment_es"):
                    lines.append(f"   💬 <i>{html.escape(str(r['comment_es'])[:280])}</i>")
        await self._send_html_chunked(
            lambda chunk: update.message.reply_text(chunk, parse_mode="HTML"),
            lines,
        )

    async def cmd_colegio(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        today_iso = datetime.now(ZoneInfo(self.settings.timezone)).date().isoformat()
        upcoming = await self.db.list_upcoming_school_events(today_iso, limit=8)
        absences = await self.db.list_recent_school_events(event_types=("absence",), limit=5)
        messages = await self.db.list_recent_school_events(event_types=("message",), limit=5)

        if not upcoming and not absences and not messages:
            await update.message.reply_text(
                "🎒 <b>Escuela de Aythana (Esemtia)</b>\n\n"
                "✨ No hay avisos, exámenes ni ausencias recientes.\n\n"
                "💡 <i>Consejo:</i> activa los avisos por email en Esemtia (o añade el enlace iCal en Home Assistant) y también puedes enviarme capturas o PDFs de Esemtia aquí.",
                parse_mode="HTML",
            )
            return

        type_icons = {"exam": "📝", "homework": "📚", "trip": "🚌", "meeting": "📅"}
        lines = ["🎒 <b>Escuela de Aythana (Esemtia)</b>"]
        if upcoming:
            lines.append("\n📅 <b>Próximos exámenes, deberes y salidas:</b>")
            for ev in upcoming:
                icon = type_icons.get(str(ev["event_type"]), "📅")
                stu = f"[{html.escape(str(ev['student_name'])[:30])}] " if ev.get("student_name") else ""
                d_str = f" — <b>{html.escape(str(ev['event_date']))}</b>" if ev.get("event_date") else ""
                lines.append(f"{icon} {stu}{html.escape(str(ev['title_es'])[:140])}{d_str}")
        if absences:
            lines.append("\n🚨 <b>Ausencias recientes:</b>")
            for ab in absences:
                stu = f"[{html.escape(str(ab['student_name'])[:30])}] " if ab.get("student_name") else ""
                d_str = f" ({html.escape(str(ab['event_date']))})" if ab.get("event_date") else ""
                lines.append(f"• {stu}{html.escape(str(ab['title_es'])[:140])}{d_str}")
        if messages:
            lines.append("\n📬 <b>Últimos avisos traducidos:</b>")
            for m in messages:
                lines.append(f"• <b>{html.escape(str(m['title_es'])[:140])}</b>")
                if m.get("summary_es"):
                    lines.append(f"  {html.escape(str(m['summary_es'])[:160])}")
        lines.append("\n🎓 Ver notas: /notas")
        await self._send_html_chunked(
            lambda chunk: update.message.reply_text(chunk, parse_mode="HTML"),
            lines,
        )

    async def cmd_scan(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid != self.settings.karim_telegram_id or not update.message:
            return
        if self.orchestrator is None:
            await update.message.reply_text("⚠️ Connexion Google pas encore prête.")
            return
        days = 30
        if context.args:
            try:
                days = max(1, min(90, int(context.args[0])))
            except ValueError:
                await update.message.reply_text("Usage : /scan 30 (nombre de jours entre 1 et 90)")
                return
        if self._scan_lock.locked():
            await update.message.reply_text("⏳ Un rattrapage est déjà en cours, attendez la fin.")
            return
        async with self._scan_lock:
            await update.message.reply_text(
                f"📥 Rattrapage silencieux des {days} derniers jours lancé (sans spammer Veruska)..."
            )
            now = datetime.now(ZoneInfo(self.settings.timezone))
            try:
                stats = await self.orchestrator.backfill_gmail_silently(days, now)
            except Exception as exc:
                logger.exception("Silent backfill failed")
                await update.message.reply_text(
                    f"❌ Échec du rattrapage ({days} jours) : {type(exc).__name__}: {exc}"
                )
                return
            await update.message.reply_text(
                f"✅ Rattrapage terminé ({days} jours)\n\n"
                f"• 📁 Documents archivés dans Drive : {stats.get('archived', 0)}\n"
                f"• 📌 Tâches / factures créées : {stats.get('tasks_created', 0)}\n"
                f"• 🪪 Expirations détectées : {stats.get('expiries_found', 0)}\n"
                f"• ⚠️ Erreurs : {stats.get('errors', 0)}\n\n"
                "📊 Google Sheet Control_Facturas_Veruska et capteurs Home Assistant mis à jour."
            )

    async def _search_and_send_docs(
        self, message: Any, bot: Any, chat_id: int, query: str
    ) -> None:
        hits = await self.db.search_documents(query, limit=3)
        if not hits:
            await message.reply_text(f"No encontré ningún documento guardado para «{query}».")
            return
        await message.reply_text(f"Encontré {len(hits)} documento(s) para «{query}», te los envío ahora:")
        for doc in hits:
            sent = await self._send_document_attachment(bot, chat_id, int(doc["id"]))
            if not sent:
                await message.reply_text(f"📄 {doc['title']} ({doc['sender_org']}) — {doc['summary_es']}")

    # --- Media, Voice & Text Handlers ---

    async def handle_media(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message:
            return
        await update.message.reply_text("🔍 Estoy leyendo el documento, un segundito...")
        try:
            if update.message.photo:
                tg_file = await update.message.photo[-1].get_file()
                file_bytes = bytes(await tg_file.download_as_bytearray())
                mime_type, filename = "image/jpeg", "carta.jpg"
            elif update.message.document:
                tg_file = await update.message.document.get_file()
                file_bytes = bytes(await tg_file.download_as_bytearray())
                mime_type = update.message.document.mime_type or "application/pdf"
                filename = update.message.document.file_name or "documento.pdf"
            else:
                return

            now = datetime.now(ZoneInfo(self.settings.timezone))
            result = await self.orchestrator.process_paper_document(
                file_bytes=file_bytes,
                mime_type=mime_type,
                filename=filename,
                caption=update.message.caption or "",
                now=now,
            )
            triage: TriageResult = result["triage"]
            card = format_veruska_card(
                triage,
                calendar_added=result["calendar_added"],
                price_hike_pct=result.get("price_hike_pct"),
            )
            if int(result.get("grades_saved") or 0) > 0:
                card += f"\n\n🎓 <b>{int(result['grades_saved'])} nota(s) de Esemtia guardadas</b> (mira /notas)"
            kb = (
                build_veruska_task_keyboard(int(result["task_id"]), can_reply=result["can_reply"])
                if result.get("task_id")
                else None
            )
            await update.message.reply_text(card, parse_mode="HTML", reply_markup=kb)
        except AIAnalysisError:
            await update.message.reply_text(
                "😅 No pude leer bien la foto. ¿Puedes intentar sacar otra con un poco más de luz?"
            )
        except Exception:
            logger.exception("Error processing paper document")
            await update.message.reply_text("Hubo un problema técnico al guardar el documento. Inténtalo de nuevo en un momento.")

    async def handle_voice(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message or not update.message.voice:
            return
        tg_file = await update.message.voice.get_file()
        voice_bytes = bytes(await tg_file.download_as_bytearray())
        await self._process_user_input(update.message, context.bot, uid, text=None, voice_bytes=voice_bytes)

    async def handle_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        if uid is None or not update.message or not update.message.text:
            return
        await self._process_user_input(update.message, context.bot, uid, text=update.message.text.strip(), voice_bytes=None)

    async def _process_user_input(
        self,
        message: Any,
        bot: Any,
        uid: int,
        text: str | None,
        voice_bytes: bytes | None,
    ) -> None:
        # 1. If user is currently supplying a reply instruction for a task
        if uid in self._pending_reply_task:
            task_id = self._pending_reply_task.pop(uid)
            await self._compose_and_show_draft(message, uid, task_id, text or "", voice_bytes)
            return

        # 2. If user is editing an existing draft
        if uid in self._pending_edit_draft:
            draft_id = self._pending_edit_draft.pop(uid)
            await self._revise_and_show_draft(message, draft_id, text or "", voice_bytes)
            return

        # 2b. If user is supplying a destination email for a draft
        if uid in self._pending_manual_email_draft:
            draft_id = self._pending_manual_email_draft.pop(uid)
            match = _EMAIL_ADDR_RE.search(text or "")
            if not match:
                self._pending_manual_email_draft[uid] = draft_id
                await message.reply_text(
                    "📧 No encontré una dirección de correo válida. Escríbela así, por ejemplo: <code>gestor@caixabank.es</code>",
                    parse_mode="HTML",
                )
                return
            to_email = match.group(0).strip()
            existing = await self.db.get_draft_reply(draft_id)
            if not existing:
                await message.reply_text("No encontré ese borrador.")
                return
            await self.db.update_draft_to_email(draft_id, to_email)
            import json as _json

            att_titles: list[str] = []
            try:
                for did_att in _json.loads(existing.get("attachment_doc_ids") or "[]"):
                    d = await self.db.get_document(int(did_att))
                    if d:
                        att_titles.append(str(d["title"]))
            except (ValueError, TypeError):
                pass
            await self._send_draft_preview(
                message,
                draft_id,
                to_email,
                str(existing["subject"]),
                str(existing["body_formal"]),
                str(existing["summary_es"]),
                attachment_titles=att_titles,
            )
            return

        # 3. General conversational intent via Gemini
        active = await self.db.list_active_tasks()
        today = datetime.now(ZoneInfo(self.settings.timezone)).date()
        if active:
            task_lines = []
            for t in active[:12]:
                due = t.get("due_date") or "sin fecha"
                overdue = " [VENCIDA]" if t.get("due_date") and str(t["due_date"])[:10] < today.isoformat() else ""
                amt = f" | {t['amount']:.2f} {t.get('currency') or 'EUR'}" if t.get("amount") is not None else ""
                task_lines.append(f"- {t['title_es']} (urgencia: {t['urgency']}{amt} | vence: {due}{overdue})")
            tasks_summary = f"Hoy es {today.isoformat()}.\n" + "\n".join(task_lines)
        else:
            tasks_summary = f"Hoy es {today.isoformat()}. Ninguna tarea pendiente."
        history = await self.db.get_conversation(uid, limit=12)
        prof = await self.db.get_profile()
        from veruska_bot.models import PROFILE_FIELDS

        profile_summary = "\n".join(
            f"- {PROFILE_FIELDS.get(k, k)}: {v}" for k, v in prof.items()
        )
        try:
            intent_res = await self.ai.understand_chat_or_voice(
                text, voice_bytes, history, tasks_summary, profile_summary=profile_summary
            )
        except AIAnalysisError:
            await message.reply_text("Perdona, no te entendí bien. ¿Me lo puedes repetir?")
            return

        await self.db.append_conversation(uid, "user", text or "[nota de voz]")
        await self.db.append_conversation(uid, "assistant", intent_res.reply_es)

        if intent_res.intent == "search_document" and intent_res.search_query:
            await self._search_and_send_docs(message, bot, uid, intent_res.search_query)
            return

        if intent_res.intent == "draft_reply":
            await self._start_ad_hoc_draft(
                message,
                intent_res.recipient_query or "",
                intent_res.draft_instruction or text or "",
                voice_bytes,
                attachment_queries=list(intent_res.attachment_queries or []),
                raw_text=text or "",
            )
            return

        await message.reply_text(intent_res.reply_es)
        if voice_bytes is not None and getattr(self.settings, "enable_voice_replies", False):
            await self._send_tts_audio(bot, uid, intent_res.reply_es, title="Respuesta de tu asistente")

    async def _safe_refresh_dashboards(self) -> None:
        fn = getattr(self.orchestrator, "refresh_dashboards", None)
        if fn is not None and inspect.iscoroutinefunction(fn):
            await fn()

    async def _send_tts_audio(self, bot: Any, chat_id: int, text: str, title: str = "Explicación") -> bool:
        try:
            wav_bytes = await self.ai.synthesize_speech_es(text)
            bio = io.BytesIO(wav_bytes)
            bio.name = "explicacion.wav"
            await bot.send_audio(chat_id=chat_id, audio=bio, filename="explicacion.wav", title=title)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("TTS synthesis or send_audio failed: %s", exc)
            return False

    async def _compose_and_show_draft(
        self, message: Any, uid: int, task_id: int, user_intent: str, voice_bytes: bytes | None
    ) -> None:
        task = await self.db.get_task(task_id)
        doc = await self.db.get_document(int(task["document_id"])) if task and task.get("document_id") else None
        context_text = f"{task['title_es']}\n{task['description_es']}\n{doc['searchable_text'] if doc else ''}" if task else ""
        is_catalan_doc = (
            (doc is not None and doc.get("detected_language") == "ca")
            or (doc is not None and doc.get("category") == "07_Escuela_Aythana")
            or (task is not None and task.get("category") == "07_Escuela_Aythana")
            or bool(_SCHOOL_RE.search(context_text))
            or bool(_CATALAN_INST_RE.search(context_text))
        )
        recipient_lang = "ca" if is_catalan_doc else "es"
        prof = await self.db.get_profile()
        # Extract attachment hints if Veruska explicitly says "adjunta / envía mi NIE / padrón..."
        att_queries: list[str] = []
        if user_intent and re.search(r"(?<!\w)(?:adjunt\w*|env[ií]\w*\s+mi)(?!\w)", user_intent, re.IGNORECASE):
            att_queries = list(dict.fromkeys(_ATTACH_HINT_RE.findall(user_intent)))
        att_doc_ids, att_titles, missing_atts = await self._resolve_attachment_queries(att_queries)
        try:
            draft_res = await self.ai.compose_formal_reply(
                user_intent, context_text, recipient_lang, voice_bytes, profile_context=prof
            )
        except AIAnalysisError:
            await message.reply_text("No pude redactar el borrador. Dime en una frase qué quieres responder.")
            return

        to_email = doc.get("contact_email") if doc else None
        draft_id = await self.db.create_draft_reply(
            gmail_thread_id=doc.get("gmail_thread_id") if doc else None,
            gmail_message_id=doc.get("rfc_message_id") if doc else None,
            to_email=to_email,
            subject=draft_res.subject,
            target_language=draft_res.target_language,
            body_formal=draft_res.body_formal,
            summary_es=draft_res.summary_es,
            attachment_doc_ids=att_doc_ids,
        )
        await self._send_draft_preview(
            message,
            draft_id,
            to_email,
            draft_res.subject,
            draft_res.body_formal,
            draft_res.summary_es,
            attachment_titles=att_titles,
            missing_attachments=missing_atts,
        )

    async def _resolve_attachment_queries(
        self, queries: list[str]
    ) -> tuple[list[int], list[str], list[str]]:
        doc_ids: list[int] = []
        found_titles: list[str] = []
        missing: list[str] = []
        for q in queries:
            clean = q.strip()
            if not clean:
                continue
            if len(doc_ids) >= 3:
                missing.append(f"{clean} (límite 3 adjuntos)")
                continue
            hits = await self.db.search_documents(clean, limit=1)
            if hits and hits[0].get("drive_file_id"):
                did = int(hits[0]["id"])
                if did not in doc_ids:
                    doc_ids.append(did)
                    found_titles.append(str(hits[0]["title"]))
            else:
                missing.append(clean)
        return doc_ids, found_titles, missing

    async def _download_draft_attachments(self, draft: dict[str, Any]) -> tuple[list[Any], list[str]]:
        import json as _json

        from veruska_bot.models import Attachment

        raw_ids = draft.get("attachment_doc_ids") or "[]"
        try:
            doc_ids = _json.loads(raw_ids) if isinstance(raw_ids, str) else list(raw_ids)
        except (ValueError, TypeError):
            return [], []
        if not doc_ids:
            return [], []
        if self.drive is None:
            return [], ["Drive no disponible"]

        attachments: list[Attachment] = []
        failed: list[str] = []
        total_bytes = 0
        for did in doc_ids[:3]:
            doc = await self.db.get_document(int(did))
            if not doc or not doc.get("drive_file_id"):
                failed.append(f"documento #{did}")
                continue
            title = str(doc.get("title") or f"documento #{did}")
            try:
                content, fname, mime = await self.drive.download_bytes(str(doc["drive_file_id"]))
                if total_bytes + len(content) > 10 * 1024 * 1024:
                    failed.append(f"{title} (>10 MB)")
                    continue
                total_bytes += len(content)
                attachments.append(Attachment(filename=fname, mime_type=mime, data=content))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed downloading Drive attachment doc %s: %s", did, exc)
                failed.append(title)
        return attachments, failed

    async def _start_ad_hoc_draft(
        self,
        message: Any,
        recipient_query: str,
        instruction: str,
        voice_bytes: bytes | None,
        attachment_queries: list[str] | None = None,
        raw_text: str = "",
    ) -> None:
        direct_email_match = _EMAIL_ADDR_RE.search(f"{recipient_query} {instruction} {raw_text}")
        to_email: str | None = direct_email_match.group(0).strip() if direct_email_match else None
        if not to_email and recipient_query:
            to_email = await self.db.find_known_sender_email(recipient_query)
        if not to_email and self.gmail and recipient_query:
            try:
                to_email = await self.gmail.search_sender_by_query(recipient_query)
            except Exception:  # noqa: BLE001
                to_email = None
        target_for_school = recipient_query.strip() or instruction.strip()
        is_school = bool(_SCHOOL_RE.search(target_for_school))
        prof = await self.db.get_profile()
        if not to_email and is_school and recipient_query.strip() and prof.get("school_email"):
            to_email = prof["school_email"]
        recipient_lang = (
            "ca"
            if is_school or bool(_CATALAN_INST_RE.search(recipient_query))
            else "es"
        )
        att_doc_ids, att_titles, missing_atts = await self._resolve_attachment_queries(attachment_queries or [])
        try:
            draft_res = await self.ai.compose_formal_reply(
                instruction,
                f"Destinatario: {recipient_query}",
                recipient_lang,
                voice_bytes,
                profile_context=prof,
            )
        except AIAnalysisError:
            await message.reply_text("No pude redactar el borrador ahora mismo. Inténtalo de nuevo en un momento.")
            return
        draft_id = await self.db.create_draft_reply(
            gmail_thread_id=None,
            gmail_message_id=None,
            to_email=to_email,
            subject=draft_res.subject,
            target_language=draft_res.target_language,
            body_formal=draft_res.body_formal,
            summary_es=draft_res.summary_es,
            attachment_doc_ids=att_doc_ids,
        )
        await self._send_draft_preview(
            message,
            draft_id,
            to_email,
            draft_res.subject,
            draft_res.body_formal,
            draft_res.summary_es,
            attachment_titles=att_titles,
            missing_attachments=missing_atts,
        )

    async def _revise_and_show_draft(
        self, message: Any, draft_id: int, change_request: str, voice_bytes: bytes | None
    ) -> None:
        import json as _json

        existing = await self.db.get_draft_reply(draft_id)
        if not existing:
            await message.reply_text("No encontré ese borrador.")
            return
        prof = await self.db.get_profile()
        try:
            draft_res = await self.ai.compose_formal_reply(
                change_request,
                f"Borrador anterior:\nAsunto: {existing['subject']}\n{existing['body_formal']}",
                existing["target_language"],
                voice_bytes,
                profile_context=prof,
            )
        except AIAnalysisError:
            await message.reply_text("No pude actualizar el borrador ahora mismo. Inténtalo otra vez.")
            return
        await self.db.update_draft_body(draft_id, draft_res.body_formal, draft_res.summary_es)
        att_titles: list[str] = []
        try:
            for did in _json.loads(existing.get("attachment_doc_ids") or "[]"):
                d = await self.db.get_document(int(did))
                if d:
                    att_titles.append(str(d["title"]))
        except (ValueError, TypeError):
            pass
        await self._send_draft_preview(
            message,
            draft_id,
            existing.get("to_email"),
            existing["subject"],
            draft_res.body_formal,
            draft_res.summary_es,
            attachment_titles=att_titles,
        )

    async def _send_draft_preview(
        self,
        message: Any,
        draft_id: int,
        to_email: str | None,
        subject: str,
        body_formal: str,
        summary_es: str,
        attachment_titles: list[str] | None = None,
        missing_attachments: list[str] | None = None,
    ) -> None:
        from veruska_bot.gmail_service import format_email_parts

        clean_body, _ = format_email_parts(body_formal)
        if to_email:
            header = (
                f"✉️ <b>Borrador listo</b>\n"
                f"📬 <b>Para:</b> <code>{html.escape(to_email)}</code>\n"
                f"📌 <b>Asunto:</b> {html.escape(subject)}"
            )
        else:
            header = (
                "📝 <b>Texto listo para copiar y pegar</b>\n"
                "<i>(No hay correo al que responder directamente, puedes pegarlo en la web o WhatsApp)</i>"
            )
        att_lines = ""
        if attachment_titles:
            joined = ", ".join(html.escape(t) for t in attachment_titles)
            att_lines += f"\n📎 <b>Adjuntos de Drive:</b> {joined}"
        if missing_attachments:
            miss = ", ".join(html.escape(m) for m in missing_attachments)
            att_lines += f"\n⚠️ <i>No encontrado en Drive: {miss}</i>"
        text = (
            f"{header}{att_lines}\n\n"
            f"💬 <b>Resumen:</b> {html.escape(summary_es)}\n\n"
            f"<blockquote>{html.escape(clean_body)}</blockquote>"
        )
        await message.reply_text(
            text,
            parse_mode="HTML",
            reply_markup=build_draft_keyboard(draft_id, has_email=bool(to_email)),
        )

    async def _dismiss_message(self, query: Any, fallback_html: str) -> None:
        """Delete a resolved card cleanly; fall back to compact strikethrough text if >48h old."""
        msg = getattr(query, "message", None)
        delete_fn = getattr(msg, "delete", None)
        if delete_fn is not None:
            try:
                await delete_fn()
                return
            except Exception as exc:  # noqa: BLE001
                logger.debug("Could not delete Telegram message (falling back to edit): %s", exc)
        try:
            await query.edit_message_text(fallback_html, parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            logger.debug("Could not edit Telegram message after dismiss: %s", exc)

    # --- Inline Button Callbacks ---

    async def handle_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        uid = self._is_authorized(update)
        query = update.callback_query
        if uid is None or query is None or not query.data:
            return

        parts = query.data.split(":", 1)
        action = parts[0]
        target = parts[1] if len(parts) > 1 else ""

        if action == "tut":
            if target == "audio":
                await query.answer("🎧 Preparando guía por voz...")
                ok = await self._send_tts_audio(
                    context.bot, uid, TUTORIAL_AUDIO_SCRIPT, title="Guía de tu asistente"
                )
                if not ok:
                    await context.bot.send_message(
                        chat_id=uid,
                        text="😅 No pude preparar el audio ahora mismo, pero puedes tocar los botones de arriba para verlo paso a paso.",
                    )
                return
            page_html = TUTORIAL_PAGES.get(target, TUTORIAL_PAGES["home"])
            await query.answer()
            try:
                await query.edit_message_text(
                    page_html,
                    parse_mode="HTML",
                    reply_markup=build_tutorial_keyboard(),
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("Tutorial page edit skipped (likely unchanged): %s", exc)
            return

        if action == "done":
            tid = int(target)
            task = await self.db.get_task(tid)
            if not task or task["status"] in ("done", "handled_by_karim"):
                msg = (
                    "Karim ya se encarga de esto 👍"
                    if task and task["status"] == "handled_by_karim"
                    else "Esta tarea ya estaba marcada como hecha 👍"
                )
                await query.answer(msg, show_alert=False)
                await self._dismiss_message(query, f"✅ <b>{html.escape(msg)}</b>")
                return
            await self.db.update_task_status(tid, "done")
            await query.answer("¡Genial! Marcado como hecho ✅")
            await self._dismiss_message(
                query,
                f"✅ <b>Hecho:</b> <s>{html.escape(str(task['title_es']))}</s>",
            )
            if self.ha and task.get("ha_todo_uid"):
                await self.ha.complete_todo(str(task["ha_todo_uid"]))
            await self._safe_refresh_dashboards()
            return

        if action == "tts":
            tid = int(target)
            task = await self.db.get_task(tid)
            if not task:
                await query.answer("No encontré esta tarea.")
                return
            await query.answer("🎧 Preparando audio...")
            due_part = f" Fecha límite: {task['due_date']}." if task.get("due_date") else ""
            amt_part = (
                f" Importe: {task['amount']:.2f} {task.get('currency') or 'euros'}."
                if task.get("amount") is not None
                else ""
            )
            spoken = f"Hola Veruska. Sobre {task['title_es']}. {task['description_es']}.{amt_part}{due_part}"
            ok = await self._send_tts_audio(context.bot, uid, spoken, title=str(task["title_es"])[:40])
            if not ok:
                await context.bot.send_message(
                    chat_id=uid,
                    text="😅 No pude generar el audio ahora mismo, pero tienes todo el resumen justo arriba.",
                )
            return

        if action == "snooze":
            tid = int(target)
            task = await self.db.get_task(tid)
            if not task or task["status"] in ("done", "handled_by_karim"):
                await query.answer("Esta tarea ya estaba cerrada 👍")
                return
            until = (datetime.now(ZoneInfo(self.settings.timezone)) + timedelta(days=3)).replace(hour=10, minute=0)
            await self.db.update_task_status(tid, "snoozed", snooze_until=until.isoformat())
            await query.answer("Perfecto, te lo recuerdo en 3 días ⏰")
            return

        if action == "explain":
            tid = int(target)
            task = await self.db.get_task(tid)
            if not task:
                await query.answer("No encontré el detalle de esta tarea.")
                return
            doc = await self.db.get_document(int(task["document_id"])) if task.get("document_id") else None
            await query.answer("Te preparo una explicación sencilla...")
            try:
                explanation = await self.ai.explain_more(
                    f"{task['title_es']}: {task['description_es']}",
                    doc["searchable_text"] if doc else task["description_es"],
                )
            except AIAnalysisError:
                explanation = (
                    "No pude generar una explicación más detallada ahora mismo. "
                    "Si quieres, pulsa «📩 Pasar a Karim» para que lo revise contigo."
                )
            sender_org = str(doc.get("sender_org") or "") if doc else ""
            guide = lookup_barcelona_guide(sender_org, f"{task['title_es']} {task['description_es']}")
            if guide:
                papers = ", ".join(guide.checklist)
                explanation += (
                    f"\n\n🏛️ Guía {guide.name}\n"
                    f"📋 Papeles útiles: {papers}\n"
                    f"🔗 Web oficial: {guide.official_url}"
                )
            await context.bot.send_message(chat_id=uid, text=f"💡 Explicación paso a paso:\n\n{explanation}")
            return

        if action == "reply":
            tid = int(target)
            task = await self.db.get_task(tid)
            if not task or task["status"] in ("done", "handled_by_karim"):
                await query.answer("Esta tarea ya está cerrada 👍")
                return
            self._pending_reply_task[uid] = tid
            await query.answer("Listo para redactar ✍️")
            await context.bot.send_message(
                chat_id=uid,
                text="🎤 Envíame una nota de voz (o escribe) diciendo con tus palabras qué quieres responder, y yo lo redacto formalmente.",
            )
            return

        if action == "karim":
            tid = int(target)
            task = await self.db.get_task(tid)
            if not task or task["status"] in ("done", "handled_by_karim"):
                await query.answer("Esta tarea ya estaba cerrada 👍")
                return
            await query.answer("Enviado a Karim 📩")
            await self.send_karim_alert(task=task, reason="veruska_handoff", bot_override=context.bot)
            await context.bot.send_message(chat_id=uid, text="📩 Se lo he pasado a Karim con el documento.")
            return

        if action in ("send", "draft", "edit", "cancel", "set_to"):
            did = int(target)
            draft = await self.db.get_draft_reply(did)
            if not draft or draft["status"] != "pending_confirm":
                await query.answer("Este borrador ya fue procesado.")
                return
            if action == "set_to":
                self._pending_manual_email_draft[uid] = did
                await query.answer("Escribe el email destinatario 📧")
                await context.bot.send_message(
                    chat_id=uid,
                    text="📧 Escribe la dirección de correo a la que quieres enviarlo (por ejemplo: <code>gestor@caixabank.es</code>):",
                    parse_mode="HTML",
                )
                return
            if action == "cancel":
                await self.db.update_draft_status(did, "cancelled")
                await query.answer("Cancelado ❌")
                await query.edit_message_text("❌ Borrador cancelado.")
                return
            if action == "edit":
                self._pending_edit_draft[uid] = did
                await query.answer("Dime qué cambiar ✏️")
                await context.bot.send_message(chat_id=uid, text="🎤 Dime por voz o texto qué quieres cambiar en el borrador.")
                return
            if self.gmail is None or not draft.get("to_email"):
                await query.answer("No hay correo electrónico configurado.")
                return
            if action == "send":
                attachments, failed_atts = await self._download_draft_attachments(draft)
                if failed_atts:
                    await query.answer("Error con los adjuntos ⚠️")
                    await context.bot.send_message(
                        chat_id=uid,
                        text=(
                            "⚠️ No envié el correo porque no pude adjuntar: "
                            + ", ".join(failed_atts)
                            + ". Inténtalo de nuevo o edita el borrador."
                        ),
                    )
                    return
                try:
                    detailed_fn = getattr(self.gmail, "send_email_detailed", None)
                    if inspect.iscoroutinefunction(detailed_fn):
                        sent_msg_id, sent_thread_id = await detailed_fn(
                            to_email=str(draft["to_email"]),
                            subject=str(draft["subject"]),
                            body=str(draft["body_formal"]),
                            thread_id=draft.get("gmail_thread_id"),
                            reply_to_message_id=draft.get("gmail_message_id"),
                            attachments=attachments or None,
                        )
                    else:
                        sent_msg_id = await self.gmail.send_email(
                            to_email=str(draft["to_email"]),
                            subject=str(draft["subject"]),
                            body=str(draft["body_formal"]),
                            thread_id=draft.get("gmail_thread_id"),
                            reply_to_message_id=draft.get("gmail_message_id"),
                            attachments=attachments or None,
                        )
                        sent_thread_id = draft.get("gmail_thread_id")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed sending Gmail draft %s: %s", did, exc)
                    await query.answer("No pude enviar el email ahora mismo 😅")
                    return
                now_iso = datetime.now(ZoneInfo(self.settings.timezone)).isoformat()
                await self.db.mark_draft_sent(did, str(sent_msg_id), sent_thread_id or None, now_iso)
                await query.answer("¡Email enviado! 📤")
                att_note = f" (con {len(attachments)} adjunto(s) 📎)" if attachments else ""
                await query.edit_message_text(f"✅ Email enviado a {draft['to_email']}{att_note}.")
                return
            if action == "draft":
                attachments, failed_atts = await self._download_draft_attachments(draft)
                if failed_atts:
                    await query.answer("Error con los adjuntos ⚠️")
                    await context.bot.send_message(
                        chat_id=uid,
                        text=(
                            "⚠️ No guardé el borrador porque no pude adjuntar: "
                            + ", ".join(failed_atts)
                            + "."
                        ),
                    )
                    return
                try:
                    await self.gmail.create_draft(
                        to_email=str(draft["to_email"]),
                        subject=str(draft["subject"]),
                        body=str(draft["body_formal"]),
                        thread_id=draft.get("gmail_thread_id"),
                        attachments=attachments or None,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed saving Gmail draft %s: %s", did, exc)
                    await query.answer("No pude guardar el borrador ahora mismo 😅")
                    return
                await self.db.update_draft_status(did, "saved_draft")
                await query.answer("Guardado en borradores de Gmail 📝")
                att_note = f" (con {len(attachments)} adjunto(s) 📎)" if attachments else ""
                await query.edit_message_text(f"📝 Borrador guardado en Gmail para {draft['to_email']}{att_note}.")
                return

        if action == "fup_done":
            did = int(target)
            await self.db.update_draft_followup_status(did, "dismissed")
            await query.answer("Perfecto, seguimiento cerrado ✅")
            await self._dismiss_message(query, "✅ <b>Seguimiento cerrado</b>")
            return

        if action == "fup_retry":
            did = int(target)
            orig = await self.db.get_draft_reply(did)
            if not orig:
                await query.answer("No encontré ese correo.")
                return
            if orig.get("followup_status") not in ("reminded", "watching"):
                await query.answer("Este seguimiento ya fue gestionado 👍")
                return
            await query.answer("Preparando recordatorio educado ✍️")
            prof = await self.db.get_profile()
            try:
                draft_res = await self.ai.compose_formal_reply(
                    "Escribe un breve y educado recordatorio preguntando si han podido revisar mi correo anterior.",
                    f"Correo anterior enviado a {orig.get('to_email')}:\nAsunto: {orig['subject']}\n{orig['body_formal']}",
                    str(orig.get("target_language") or "es"),
                    profile_context=prof,
                )
            except AIAnalysisError:
                await context.bot.send_message(
                    chat_id=uid, text="😅 No pude preparar el recordatorio ahora mismo. Inténtalo en un momento."
                )
                return
            thread_id = orig.get("sent_thread_id") or orig.get("gmail_thread_id")
            new_id = await self.db.create_draft_reply(
                gmail_thread_id=thread_id,
                gmail_message_id=orig.get("gmail_message_id"),
                to_email=orig.get("to_email"),
                subject=draft_res.subject,
                target_language=draft_res.target_language,
                body_formal=draft_res.body_formal,
                summary_es=draft_res.summary_es,
            )
            if query.message is not None:
                await self._send_draft_preview(
                    query.message,
                    new_id,
                    orig.get("to_email"),
                    draft_res.subject,
                    draft_res.body_formal,
                    draft_res.summary_es,
                )
            else:
                class _BotMsgProxy:
                    def __init__(self, b: Any, cid: int) -> None:
                        self._b, self._cid = b, cid

                    async def reply_text(self, text: str, **kw: Any) -> Any:
                        return await self._b.send_message(chat_id=self._cid, text=text, **kw)

                await self._send_draft_preview(
                    _BotMsgProxy(context.bot, uid),
                    new_id,
                    orig.get("to_email"),
                    draft_res.subject,
                    draft_res.body_formal,
                    draft_res.summary_es,
                )
            await self.db.update_draft_followup_status(did, "dismissed")
            return

        if action == "scam_ign":
            await query.answer("Perfecto, ignorado ✅")
            await self._dismiss_message(query, "🗑️ <i>Aviso sospechoso ignorado</i>")
            return

        if action == "scam_karim":
            await query.answer("Aviso enviado a Karim 📩")
            await context.bot.send_message(
                chat_id=self.settings.karim_telegram_id,
                text="🚨 Veruska souhaite que vous vérifiiez un email suspect détecté comme phishing dans sa boîte Gmail.",
            )
            return

        # --- Karim safety-net callbacks ---
        if action == "k_take" and uid == self.settings.karim_telegram_id:
            tid = int(target)
            task = await self.db.get_task(tid)
            if not task or task["status"] in ("done", "handled_by_karim"):
                await query.answer("Cette tâche est déjà clôturée 👍")
                await self._dismiss_message(query, "✅ <b>Déjà clôturé</b>")
                return
            await self.db.update_task_status(tid, "handled_by_karim")
            await query.answer("Noté, vous prenez la main ✅")
            await self._dismiss_message(
                query,
                f"✅ <b>Pris en charge :</b> <s>{html.escape(str(task['title_es']))}</s>",
            )
            await context.bot.send_message(
                chat_id=self.settings.veruska_telegram_id,
                text=f"👍 Tranquila: Karim ya se encarga de «{task['title_es']}».",
            )
            if self.ha and task.get("ha_todo_uid"):
                await self.ha.complete_todo(str(task["ha_todo_uid"]))
            await self._safe_refresh_dashboards()
            return

        if action == "k_remind" and uid == self.settings.karim_telegram_id:
            tid = int(target)
            task = await self.db.get_task(tid)
            if not task or task["status"] in ("done", "handled_by_karim"):
                await query.answer("Cette tâche est déjà clôturée 👍")
                return
            tomorrow = (datetime.now(ZoneInfo(self.settings.timezone)) + timedelta(days=1)).replace(hour=10, minute=0)
            await self.db.update_task_status(tid, "snoozed", snooze_until=tomorrow.isoformat())
            await query.answer("Rappel doux programmé pour Veruska demain à 10h ⏰")
            return

        if action == "k_doc" and uid == self.settings.karim_telegram_id:
            doc_id = int(target)
            await query.answer("Envoi du document...")
            ok = await self._send_document_attachment(context.bot, uid, doc_id)
            if not ok:
                await context.bot.send_message(chat_id=uid, text="Impossible de récupérer la pièce jointe depuis Drive.")
            return
