from __future__ import annotations

import asyncio
import base64
import json
import re
from typing import Any, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel, ValidationError

from veruska_bot.models import (
    DRIVE_CATEGORIES,
    PROFILE_FIELDS,
    ChatIntentResult,
    EmailMessage,
    ReplyDraftResult,
    TriageResult,
)

_FINANCIAL_CONTEXT_RE = re.compile(
    r"(?<!\w)(?:iban|cuenta\s+bancaria|domiciliaci[oó]n|devoluci[oó]n|reembolso|transferencia|"
    r"caixabank|bbva|santander|sabadell|pepper|hacienda|aeat|atc\.gencat)(?!\w)",
    re.IGNORECASE,
)


def filter_profile_for_email(profile: dict[str, str], context_text: str) -> dict[str, str]:
    """Return only profile fields appropriate for the email context (never leak IBAN into unrelated emails)."""
    if not profile:
        return {}
    is_financial = bool(_FINANCIAL_CONTEXT_RE.search(context_text or ""))
    filtered: dict[str, str] = {}
    for key, val in profile.items():
        if not val:
            continue
        if key == "bank_iban" and not is_financial:
            continue
        filtered[key] = val
    return filtered

TModel = TypeVar("TModel", bound=BaseModel)

MAX_GEMINI_ATTACHMENT_BYTES = 10 * 1024 * 1024
SUPPORTED_MULTIMODAL_MIMES = (
    "application/pdf",
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/heic",
    "image/heif",
)

_CATEGORIES_LIST = ", ".join(DRIVE_CATEGORIES)

_TRIAGE_SYSTEM_PROMPT = f"""Eres el asistente administrativo personal de Veruska, que vive en Barcelona (España) y habla español.
No domina los trámites administrativos ni el catalán burocrático (Generalitat, Ajuntament de Barcelona, CatSalut, Agència Tributària de Catalunya, Hacienda, colegios, bancos, suministros).

Reglas estrictas:
1. Traduce SIEMPRE todo (catalán, francés, inglés o español técnico) a un español claro, cercano, tranquilizador y SIN jerga administrativa.
2. Clasifica con precisión:
   - "ignore": publicidad, newsletters, redes sociales, marketing puro sin implicación económica ni legal.
   - "phishing_warning": correos sospechosos de estafa (falso Correos, falso banco, enlace extraño pidiendo tarjeta/claves). Explica por qué en phishing_reasons.
   - "info_archive_only": recibo ya pagado, confirmación informativa, extracto sin acción pendiente, justificante.
   - "action_needed": factura pendiente, multa, requerimiento oficial, firma, envío de documento, renovación de suscripción a revisar, respuesta requerida.
   - "appointment": cita médica (CatSalut/clínica), colegio, entrega importante, vuelo o evento con fecha y hora.
3. Escoge UNA categoría exacta de esta lista: {_CATEGORIES_LIST}.
4. summary_es: máximo 2 frases MUY cortas y claras, siempre tuteando ("tú", nunca "usted"), pensadas para leerse en 3 segundos sin esfuerzo.
5. due_date: formato exacto YYYY-MM-DD si existe fecha límite de pago/trámite; si no, null.
6. expiry_date: formato exacto YYYY-MM-DD si el documento tiene fecha de caducidad o renovación de contrato/seguro/NIE/pasaporte/tarjeta sanitaria/garantía (y clasifica NIE, pasaporte, TSI, contratos clave, pólizas y garantías en "00_Documentos_Importantes").
7. Detecta si es una renovación automática (is_subscription_renewal=true) y si además es el fin de una prueba gratuita o suscripción a cancelar antes del primer cobro (is_free_trial=true).
8. Si el documento tiene un email real de contacto (distinto de no-reply), ponlo en contact_email.
9. Si el documento es oficial/personal de Veruska (NIE, padrón, CatSalut/TSI, colegio de Aythana) y muestra claramente sus datos personales, extrae solo los presentes en extracted_profile con claves exactas de: nie, phone, address, catsalut_tsi, school_name, school_class, school_email, child_name. No inventes ni adivines nada.
10. MODO ESCUELA & ESEMTIA (multi-hijos): todo correo o documento de Esemtia (edu.esemtia.com / comunicacion.esemtia.com), colegio, escola, AMPA/AFA, menjador, sortida/excursió, autoritzacions, reunions, deures, exàmens, absències o boletín/butlletí de notas clasifícalo SIEMPRE en "07_Escuela_Aythana", tradúcelo del catalán a español súper claro y:
    - Si incluye fecha/hora de reunión, salida, examen o festivo escolar, rellena calendar_event.
    - Si contiene notas/calificaciones o un boletín escolar, extrae TODAS las materias en school_grades indicando student_name (nombre del alumno/a si aparece), subject, grade_text, grade_numeric, scale_max (pon 4 si es escala catalana ESO de 1 a 4 donde 1=suspenso y 2-4=aprobado; pon 10 si es escala 0-10), absenteeism_pct (porcentaje de absentismo si aparece), term (ej. '1a Av.'), comment_es traducido al español y is_below_average=true si es suspenso (1 en escala 1-4, <5 en escala 0-10, o NA / No assolit / No assoliment / Insuficient).
    - Si anuncia un examen, deberes, ausencia/falta, excursión, reunión o aviso importante de Esemtia, añádelo también en school_events (student_name si aparece, event_type: exam|homework|absence|trip|meeting|message).
"""


class AIAnalysisError(RuntimeError):
    """Raised when Gemini fails or returns malformed structured output."""


class AIEngine:
    """Multimodal Gemini 2.5 Flash engine for triage, OCR, voice, chat, and formal replies."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-helium",
        fallback_model: str | None = None,
        tts_model: str = "gemini-3.8-flash-lite-tts",
        client: Any | None = None,
        tts_client: Any | None = None,
    ) -> None:
        self.model = model
        self.tts_model = tts_model
        self._api_key = api_key
        if fallback_model is not None:
            self.fallback_model: str | None = fallback_model
        elif model == "gemini-3.5-flash-lite":
            self.fallback_model = "gemini-helium"
        else:
            self.fallback_model = "gemini-3.5-flash-lite"
        self._client = client if client is not None else genai.Client(api_key=api_key)
        self._tts_client = tts_client

    @staticmethod
    def _is_transient_capacity_error(exc: Exception) -> bool:
        msg = str(exc).upper()
        return any(code in msg for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED"))

    async def _call_model(self, contents: list[Any], config: types.GenerateContentConfig) -> Any:
        try:
            return await self._client.aio.models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            if (
                self.fallback_model
                and self.fallback_model != self.model
                and self._is_transient_capacity_error(exc)
            ):
                return await self._client.aio.models.generate_content(
                    model=self.fallback_model,
                    contents=contents,
                    config=config,
                )
            raise

    async def _generate_structured(
        self,
        contents: list[Any],
        schema: type[TModel],
        system_instruction: str,
    ) -> TModel:
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0.2,
        )
        try:
            response = await self._call_model(contents, config)
            raw_text = (response.text or "").strip()
            if not raw_text:
                raise AIAnalysisError("Respuesta vacía de Gemini.")
            data = json.loads(raw_text)
            return schema.model_validate(data)
        except AIAnalysisError:
            raise
        except (json.JSONDecodeError, ValidationError) as exc:
            raise AIAnalysisError(f"JSON estructurado inválido de Gemini: {exc}") from exc
        except Exception as exc:
            raise AIAnalysisError(f"Error llamando a Gemini: {exc}") from exc

    async def _generate_text(self, contents: list[Any], system_instruction: str) -> str:
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.3,
        )
        try:
            response = await self._call_model(contents, config)
            return (response.text or "").strip()
        except Exception as exc:
            raise AIAnalysisError(f"Error llamando a Gemini: {exc}") from exc

    async def analyze_email(self, email: EmailMessage) -> TriageResult:
        prompt = (
            f"Caja Gmail: {email.source_box}\n"
            f"De: {email.sender}\n"
            f"Asunto: {email.subject}\n"
            f"Fecha: {email.received_at or 'desconocida'}\n"
            f"Cuerpo:\n{email.body_text[:12000]}"
        )
        parts: list[Any] = [prompt]
        added = 0
        for att in email.attachments:
            if added >= 3:
                break
            if att.mime_type.lower() in SUPPORTED_MULTIMODAL_MIMES and len(att.data) <= MAX_GEMINI_ATTACHMENT_BYTES:
                parts.append(types.Part.from_bytes(data=att.data, mime_type=att.mime_type))
                added += 1
        return await self._generate_structured(parts, TriageResult, _TRIAGE_SYSTEM_PROMPT)

    async def analyze_paper_document(
        self, file_bytes: bytes, mime_type: str, caption: str = ""
    ) -> TriageResult:
        prompt = (
            "Veruska te ha enviado esta foto o PDF de un documento en papel recibido en Barcelona. "
            "Haz OCR completo, traduce si está en catalán u otro idioma, y extrae los datos.\n"
            f"Nota de Veruska: {caption or '(sin comentario)'}"
        )
        parts: list[Any] = [
            prompt,
            types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
        ]
        return await self._generate_structured(parts, TriageResult, _TRIAGE_SYSTEM_PROMPT)

    async def explain_more(self, doc_summary: str, original_context: str) -> str:
        system = (
            "Eres el asistente personal de Veruska en Barcelona. Tutea SIEMPRE ('tú', nunca 'usted'). "
            "A Veruska le cuesta leer textos largos, así que responde de forma MUY visual y fácil de leer:\n"
            "- Usa emoticonos claros al inicio de cada línea (📌, 💡, 💰, ⏳, 👉).\n"
            "- Frases muy cortas (máximo 12 palabras por línea).\n"
            "- Deja una línea en blanco entre cada bloque.\n"
            "- Máximo 6 líneas en total, sin tecnicismos."
        )
        prompt = f"Resumen actual:\n{doc_summary}\n\nContexto original:\n{original_context[:8000]}"
        return await self._generate_text([prompt], system)

    async def compose_formal_reply(
        self,
        user_intent: str,
        original_context: str,
        recipient_language: str,
        voice_bytes: bytes | None = None,
        profile_context: dict[str, str] | None = None,
    ) -> ReplyDraftResult:
        lang = "ca" if recipient_language.lower().startswith("ca") else "es"
        closing = "Atentament,\nVeruska Borda" if lang == "ca" else "Un cordial saludo,\nVeruska Borda"
        safe_profile = filter_profile_for_email(profile_context or {}, f"{original_context}\n{user_intent}")
        profile_block = ""
        if safe_profile:
            lines = [f"- {PROFILE_FIELDS.get(k, k)}: {v}" for k, v in safe_profile.items()]
            profile_block = (
                "\nDatos reales de Veruska disponibles (inclúyelos SOLO si son pertinentes para el trámite, p. ej. NIE/teléfono para banco o administración, clase/nombre de hija para colegio):\n"
                + "\n".join(lines)
                + "\n"
            )
        system = (
            "Redacta un correo electrónico profesional, educado, claro y bien estructurado en nombre de Veruska Borda (Barcelona).\n"
            f"Idioma del correo saliente: {'catalán formal correcto' if lang == 'ca' else 'español formal correcto'}.\n"
            "ESTRUCTURA OBLIGATORIA DE body_formal (con líneas en blanco entre cada bloque):\n"
            "1. Saludo educado en su propia línea (ej. 'Estimado equipo de CaixaBank,' o 'Buenos días,' / 'Benvolguts,'), seguido de una línea en blanco.\n"
            "2. 2 a 3 párrafos cortos y claros separados por una línea en blanco (exposición breve + petición concreta).\n"
            "3. Si enumeras varios puntos o documentos, usa una lista con guiones ('- ...').\n"
            "4. Frase de cierre cortés en su propia línea (ej. 'Quedo a la espera de su respuesta. Muchas gracias de antemano.'), seguida de una línea en blanco.\n"
            f"5. Firma exacta en dos líneas al final:\n{closing}\n\n"
            "REGLAS ESTRICTAS:\n"
            "- PROHIBIDO usar Markdown (nada de **negritas**, ### títulos ni comillas invertidas).\n"
            "- PROHIBIDO escribir 'Asunto:' o 'Subject:' dentro de body_formal.\n"
            "- PROHIBIDO poner corchetes vacíos tipo '[INSERTAR DNI]' o inventar datos personales. "
            "Si faltan datos de identificación, indica con naturalidad que quedas a disposición para facilitarlos.\n"
            "- Devuelve target_language, subject (claro y profesional), body_formal y summary_es (resumen en 1 frase sencilla en español tuteando a Veruska)."
        )
        parts: list[Any] = [
            (
                f"Contexto del correo o documento original:\n{original_context[:6000]}\n"
                f"{profile_block}\n"
                f"Lo que quiere decir Veruska (texto): {user_intent or '(ver nota de voz adjunta)'}"
            )
        ]
        if voice_bytes:
            parts.append(types.Part.from_bytes(data=voice_bytes, mime_type="audio/ogg"))
        return await self._generate_structured(parts, ReplyDraftResult, system)

    async def understand_chat_or_voice(
        self,
        text: str | None,
        voice_bytes: bytes | None,
        history: list[dict[str, Any]],
        active_tasks_summary: str,
        profile_summary: str = "",
    ) -> ChatIntentResult:
        system = (
            "Eres el asistente personal administrativo de Veruska en Telegram.\n"
            "REGLAS DE ESTILO OBLIGATORIAS (a Veruska le cuesta concentrarse leyendo párrafos largos):\n"
            "- Tutea SIEMPRE ('tú': 'Tienes', 'Te toca', NUNCA 'usted' ni 'Tiene').\n"
            "- PROHIBIDO escribir párrafos largos seguidos.\n"
            "- Usa SIEMPRE saltos de línea, líneas en blanco entre cada asunto y emoticonos claros:\n"
            "  🔴 si está vencida o muy urgente · ⚠️ si es pendiente/importante · 💰 importe · ⏳ fecha límite · 📅 cita · ✅ todo al día · 👉 pregunta/siguiente paso.\n"
            "- Cada línea debe ser súper corta (máximo 10-12 palabras).\n"
            "- Ejemplo de formato ideal para reply_es:\n"
            "  👋 ¡Hola Veruska! Tienes 2 pagos pendientes:\n\n"
            "  🔴 Cuota Pepper\n"
            "  ⏳ Venció el 23/12/2026 (¡pasada!)\n\n"
            "  ⚠️ Aviso Pepper\n"
            "  ⏳ Sin fecha límite\n\n"
            "  👉 ¿Quieres que te explique alguno o se lo paso a Karim?\n\n"
            "Clasifica su intención:\n"
            "- list_pending: pregunta qué tareas, facturas o pagos tiene pendientes.\n"
            "- search_document: pide buscar o que le envíes un documento/contrato/factura/póliza archivado (rellena search_query).\n"
            "- draft_reply: pide escribir o responder un correo a alguien (rellena recipient_query, draft_instruction y, si pide adjuntar documentos de su Drive como NIE/padrón/factura, pon sus palabras clave en attachment_queries).\n"
            "- ask_question / general_chat: pregunta administrativa, explicación o charla normal."
        )
        hist_text = "\n".join(f"{h['role']}: {h['content']}" for h in history[-8:])
        profile_section = f"\nDatos personales guardados de Veruska (si pregunta por su NIE, CatSalut, dirección, etc., dáselo directamente):\n{profile_summary}\n" if profile_summary else ""
        prompt = (
            f"Tareas activas actuales:\n{active_tasks_summary}\n"
            f"{profile_section}\n"
            f"Historial reciente:\n{hist_text or '(vacío)'}\n\n"
            f"Mensaje de Veruska: {text or '(nota de voz adjunta)'}"
        )
        parts: list[Any] = [prompt]
        if voice_bytes:
            parts.append(types.Part.from_bytes(data=voice_bytes, mime_type="audio/ogg"))
        return await self._generate_structured(parts, ChatIntentResult, system)

    async def translate_alert_for_karim(
        self,
        title_es: str,
        summary_es: str,
        action_es: str | None,
        due_date: str | None,
        amount: float | None,
        currency: str | None,
    ) -> str:
        system = (
            "Résume cette alerte administrative de Veruska en français clair et très concis (3 à 4 lignes max) "
            "pour son mari Karim (mode filet de sécurité discret)."
        )
        prompt = (
            f"Titre: {title_es}\nRésumé: {summary_es}\nAction: {action_es or 'non précisée'}\n"
            f"Échéance: {due_date or 'aucune'}\nMontant: {amount or 'n/a'} {currency or ''}"
        )
        return await self._generate_text([prompt], system)

    def _get_tts_client(self) -> Any:
        if self._tts_client is None:
            self._tts_client = genai.Client(
                api_key=self._api_key,
                http_options={"api_version": "v1beta"},
            )
        return self._tts_client

    async def synthesize_speech_es(self, text: str, voice: str = "Kore") -> bytes:
        """Synthesize a warm, calm Spanish audio WAV via Gemini 3.8 Flash-Lite TTS."""
        # Strip emojis/HTML tags/markdown symbols so TTS reads cleanly
        clean = re.sub(r"<[^>]+>", " ", text)
        clean = re.sub(r"https?://\S+", "la web oficial", clean)
        clean = re.sub(r"[^\w\s.,:;!?¡¿€%()\-/áéíóúüñÁÉÍÓÚÜÑàèòçÀÈÒÇ]", " ", clean)
        clean = re.sub(r"\s+", " ", clean).strip()[:900]
        if not clean:
            raise AIAnalysisError("Texto vacío para síntesis de voz.")

        def _synth() -> bytes:
            tts = self._get_tts_client()
            interaction = tts.interactions.create(
                model=self.tts_model,
                input=[
                    {
                        "type": "user_input",
                        "content": [
                            {
                                "type": "text",
                                "text": clean,
                                "annotations": [
                                    {
                                        "type": "speech_metadata",
                                        "style": "warm, calm, reassuring friendly Spanish voice",
                                    }
                                ],
                            }
                        ],
                    }
                ],
                response_format={"type": "audio"},
                generation_config={"speech_config": [{"voice": voice}]},
            )
            audio = getattr(interaction, "output_audio", None)
            if audio is None or not getattr(audio, "data", None):
                raise AIAnalysisError("Gemini TTS devolvió audio vacío.")
            wav_bytes = base64.b64decode(audio.data)
            if not wav_bytes:
                raise AIAnalysisError("Gemini TTS devolvió audio vacío.")
            return wav_bytes

        try:
            return await asyncio.to_thread(_synth)
        except AIAnalysisError:
            raise
        except Exception as exc:
            raise AIAnalysisError(f"Error llamando a Gemini TTS: {exc}") from exc
