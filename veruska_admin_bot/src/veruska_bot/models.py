from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

DRIVE_CATEGORIES: tuple[str, ...] = (
    "00_Documentos_Importantes",
    "01_Salud_y_Seguros",
    "02_Hacienda_e_Impuestos",
    "03_Ayuntamiento_y_Generalitat",
    "04_Banco_y_Finanzas",
    "05_Vivienda_y_Suministros",
    "06_Facturas_y_Pagos",
    "07_Escuela_Aythana",
    "07_Colegio_y_Familia",
    "08_Trabajo_y_Contratos",
    "09_Suscripciones_y_Compras",
    "10_Otros_Documentos",
)

PROFILE_FIELDS: dict[str, str] = {
    "full_name": "Nombre completo",
    "nie": "NIE / DNI",
    "phone": "Teléfono",
    "address": "Dirección",
    "catsalut_tsi": "Tarjeta sanitaria (CatSalut / TSI)",
    "bank_iban": "IBAN",
    "child_name": "Hija",
    "school_name": "Escuela / Colegio",
    "school_class": "Clase / Curso",
    "school_email": "Email del colegio",
}

EmailClassification = Literal[
    "ignore",
    "phishing_warning",
    "info_archive_only",
    "action_needed",
    "appointment",
]

Urgency = Literal["low", "medium", "high", "critical"]


_FAILING_GRADE_RE = re.compile(
    r"(?<!\w)(?:na|nm|no\s+assolit|no\s+assoliment|no\s+superat|no\s+satisfactori|"
    r"insuficien(?:t|te)|suspens[oa]?|necesita\s+mejorar|cal\s+millorar)(?!\w)",
    re.IGNORECASE,
)
_PASSING_GRADE_RE = re.compile(
    r"(?<!\w)(?:ae|an|as|assolit|notable|excel·?lent|sobresaliente|aprobado|aprovat|suficien(?:t|te)|b[eé])(?!\w)",
    re.IGNORECASE,
)
_NUMERIC_IN_TEXT_RE = re.compile(r"(?<!\d)(\d+(?:[.,]\d+)?)(?:\s*(?:/|sobre)\s*10)?(?!\d)", re.IGNORECASE)


def is_failing_grade(
    grade_text: str | None,
    grade_numeric: float | None,
    scale_max: int | None = None,
) -> bool:
    """Detect Catalan qualitative (NA/No assoliment) or numeric (<2 on 1-4 ESO scale, <5 on 0-10) failing grades."""
    text = (grade_text or "").strip()
    if text and _FAILING_GRADE_RE.search(text):
        return True
    threshold = 2.0 if scale_max == 4 else 5.0
    if grade_numeric is not None:
        return float(grade_numeric) < threshold
    if not text:
        return False
    m = _NUMERIC_IN_TEXT_RE.search(text)
    if m:
        try:
            val = float(m.group(1).replace(",", "."))
            max_bound = 4.0 if scale_max == 4 else 10.0
            if 0.0 <= val <= max_bound:
                return val < threshold
        except ValueError:
            return False
    return False


class SchoolGradeEntry(BaseModel):
    student_name: str = ""
    subject: str
    grade_text: str
    grade_numeric: float | None = None
    scale_max: int | None = None
    absenteeism_pct: float | None = None
    term: str | None = None
    comment_es: str | None = None
    is_below_average: bool = False

    @model_validator(mode="after")
    def _sync_below_average(self) -> SchoolGradeEntry:
        threshold = 2.0 if self.scale_max == 4 else 5.0
        if is_failing_grade(self.grade_text, self.grade_numeric, scale_max=self.scale_max):
            self.is_below_average = True
        elif not _FAILING_GRADE_RE.search(self.grade_text or "") and (
            (self.grade_numeric is not None and float(self.grade_numeric) >= threshold)
            or bool(_PASSING_GRADE_RE.search(self.grade_text or ""))
        ):
            self.is_below_average = False
        return self


SchoolEventType = Literal["exam", "homework", "absence", "trip", "meeting", "message"]


class SchoolEventEntry(BaseModel):
    student_name: str = ""
    event_type: SchoolEventType = "message"
    title_es: str
    event_date: str | None = None
    summary_es: str = ""

    @field_validator("event_date", mode="before")
    @classmethod
    def _validate_event_date(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                return date.fromisoformat(text[:10]).isoformat()
            except ValueError:
                return None
        return None


class CalendarEventData(BaseModel):
    title: str
    start_iso: str
    end_iso: str | None = None
    location: str | None = None


class ExtractedProfile(BaseModel):
    """Typed non-financial identity fields safe for Gemini response_schema (never includes bank_iban)."""

    nie: str | None = None
    phone: str | None = None
    address: str | None = None
    catsalut_tsi: str | None = None
    child_name: str | None = None
    school_name: str | None = None
    school_class: str | None = None
    school_email: str | None = None

    def to_non_empty_dict(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for k in (
            "nie",
            "phone",
            "address",
            "catsalut_tsi",
            "child_name",
            "school_name",
            "school_class",
            "school_email",
        ):
            raw = getattr(self, k, None)
            if isinstance(raw, str):
                val = raw.strip()
                if val and len(val) <= 200:
                    out[k] = val
        return out


class TriageResult(BaseModel):
    classification: EmailClassification
    detected_language: str = "es"
    sender_org: str = "Desconocido"
    category: str = "10_Otros_Documentos"
    urgency: Urgency = "low"
    title_es: str
    summary_es: str
    action_es: str | None = None
    amount: float | None = None
    currency: str | None = None
    due_date: str | None = None
    expiry_date: str | None = None
    iban_or_payment_ref: str | None = None
    contact_email: str | None = None
    is_subscription_renewal: bool = False
    is_free_trial: bool = False
    calendar_event: CalendarEventData | None = None
    phishing_reasons: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    extracted_profile: ExtractedProfile | None = None
    school_grades: list[SchoolGradeEntry] = Field(default_factory=list)
    school_events: list[SchoolEventEntry] = Field(default_factory=list)

    @field_validator("extracted_profile", mode="before")
    @classmethod
    def _validate_extracted_profile(cls, value: object) -> ExtractedProfile | None:
        if value is None:
            return None
        if isinstance(value, ExtractedProfile):
            return value
        if isinstance(value, dict):
            allowed = set(ExtractedProfile.model_fields.keys())
            filtered = {
                str(k).strip().lower(): str(v).strip()
                for k, v in value.items()
                if str(k).strip().lower() in allowed and v is not None and str(v).strip()
            }
            return ExtractedProfile(**filtered) if filtered else None
        return None

    @field_validator("due_date", "expiry_date", mode="before")
    @classmethod
    def _validate_iso_due_date(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                return date.fromisoformat(text[:10]).isoformat()
            except ValueError:
                return None
        return None

    @field_validator("category", mode="before")
    @classmethod
    def _validate_category(cls, value: object) -> str:
        if isinstance(value, str) and value in DRIVE_CATEGORIES:
            return value
        return "10_Otros_Documentos"


class ReplyDraftResult(BaseModel):
    target_language: str = "es"
    subject: str
    body_formal: str
    summary_es: str


class ChatIntentResult(BaseModel):
    intent: Literal[
        "list_pending",
        "search_document",
        "ask_question",
        "draft_reply",
        "general_chat",
    ]
    search_query: str | None = None
    recipient_query: str | None = None
    draft_instruction: str | None = None
    attachment_queries: list[str] = Field(default_factory=list)
    reply_es: str


class Attachment(BaseModel):
    filename: str
    mime_type: str
    data: bytes


class EmailMessage(BaseModel):
    message_id: str
    thread_id: str
    rfc_message_id: str | None = None
    source_box: Literal["inbox", "trash"]
    sender: str
    sender_email: str = ""
    subject: str = ""
    body_text: str = ""
    received_at: str | None = None
    label_ids: list[str] = Field(default_factory=list)
    is_replyable: bool = True
    attachments: list[Attachment] = Field(default_factory=list)
