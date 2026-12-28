from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class BureaucracyGuide:
    name: str
    official_url: str
    checklist: tuple[str, ...]
    tip_es: str


_CATSALUT_GUIDE = BureaucracyGuide(
    name="CatSalut / La Meva Salut",
    official_url="https://lamevasalut.gencat.cat/",
    checklist=("Tarjeta sanitaria (TSI)", "NIE o DNI", "Informe o receta anterior (si aplica)"),
    tip_es="Entra solo en lamevasalut.gencat.cat (es gratuito y oficial).",
)

_GENERIC_GENERALITAT_GUIDE = BureaucracyGuide(
    name="Generalitat de Catalunya",
    official_url="https://web.gencat.cat/",
    checklist=("NIE/DNI", "Número de expediente o identificador del trámite"),
    tip_es="Si el formulario está solo en catalán, envíame una captura y te digo qué poner en cada casilla.",
)

_SPECIFIC_GUIDES: tuple[tuple[tuple[str, ...], BureaucracyGuide], ...] = (
    (
        ("escola", "escuela", "colegio", "col·legi", "ampa", "afa", "menjador", "edubcn", "aythana", "absència", "ausencia escolar"),
        BureaucracyGuide(
            name="Escola d'Aythana / Consorci d'Educació de Barcelona",
            official_url="https://www.edubcn.cat/",
            checklist=("Autorización firmada (si es salida/excursión)", "Justificante médico o nota (si es ausencia)", "Tarjeta sanitaria TSI (para salidas)"),
            tip_es="Dime por voz qué quieres contestar al colegio y lo redacto en catalán formal perfecto.",
        ),
    ),
    (
        ("catsalut", "meva salut", "centre d'atenció primària", "ics.gencat", "salut", "tarjeta sanitaria", "tsi"),
        _CATSALUT_GUIDE,
    ),
    (
        ("extranjería", "extranjeria", "cita previa", "policía", "policia", "tie", "nie", "toma de huellas"),
        BureaucracyGuide(
            name="Extranjería / Cita Previa Oficial",
            official_url="https://icp.administracionelectronica.gob.es/",
            checklist=("Pasaporte original + copia", "TIE/NIE actual", "Volante de empadronamiento", "Justificante de cita impreso"),
            tip_es="Nunca pagues a webs privadas por una cita previa: la oficial es gratuita.",
        ),
    ),
    (
        ("ajuntament", "barcelona.cat", "empadronamiento", "empadronament", "padrón", "padron", "ibi"),
        BureaucracyGuide(
            name="Ajuntament de Barcelona",
            official_url="https://seu.barcelona.cat/",
            checklist=("NIE/DNI o pasaporte", "Contrato de alquiler o recibo reciente (para padrón)"),
            tip_es="Puedes consultar tus trámites en seu.barcelona.cat o llamando al 010.",
        ),
    ),
    (
        ("agència tributària de catalunya", "agencia tributaria de catalunya", "atc", "atc.gencat"),
        BureaucracyGuide(
            name="Agència Tributària de Catalunya (ATC)",
            official_url="https://atc.gencat.cat/",
            checklist=("NIE/DNI", "Carta de pago o código de liquidación", "Cuenta IBAN para pagar"),
            tip_es="Revisa siempre la fecha límite para evitar recargos.",
        ),
    ),
    (
        ("hacienda", "aeat", "agencia tributaria", "renta", "irpf"),
        BureaucracyGuide(
            name="Hacienda (AEAT)",
            official_url="https://sede.agenciatributaria.gob.es/",
            checklist=("NIE/DNI", "Cl@ve PIN o certificado digital", "Última declaración o nóminas"),
            tip_es="Desconfía de SMS/emails pidiendo tarjeta: Hacienda solo opera en agenciatributaria.gob.es.",
        ),
    ),
    (
        ("seguridad social", "seg-social", "tgss", "inss", "vida laboral", "baja médica"),
        BureaucracyGuide(
            name="Seguridad Social",
            official_url="https://sede.seg-social.gob.es/",
            checklist=("NIE/DNI", "Número de afiliación (NUSS)", "Cl@ve o SMS en tu móvil"),
            tip_es="Tu vida laboral y citas se gestionan gratis en sede.seg-social.gob.es.",
        ),
    ),
)


def lookup_barcelona_guide(sender_org: str, text: str = "") -> BureaucracyGuide | None:
    """Return official Spain/Catalonia portal link and checklist (specific guides beat generic Generalitat)."""
    # 1. Check all specific guides (sender_org first, then text)
    for raw in (sender_org, text):
        if not raw or not raw.strip():
            continue
        lower = raw.lower()
        for keywords, guide in _SPECIFIC_GUIDES:
            for kw in keywords:
                if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", lower):
                    return guide
        # Uppercase "CAP" only (avoids Catalan lowercase word "cap" meaning "no/any")
        if re.search(r"(?<!\w)CAP(?!\w)", raw):
            return _CATSALUT_GUIDE

    # 2. Fallback to generic Generalitat guide only when no specific guide matched
    combined = f"{sender_org} {text}".lower()
    for kw in ("generalitat", "gencat", "ensenyament", "beca"):
        if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", combined):
            return _GENERIC_GENERALITAT_GUIDE
    return None
