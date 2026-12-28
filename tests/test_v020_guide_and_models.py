from veruska_bot.barcelona_guide import lookup_barcelona_guide
from veruska_bot.config import Settings
from veruska_bot.models import DRIVE_CATEGORIES, TriageResult


def test_vault_category_expiry_date_and_new_settings():
    assert "00_Documentos_Importantes" in DRIVE_CATEGORIES
    assert len(DRIVE_CATEGORIES) == 11

    res = TriageResult(
        classification="info_archive_only",
        detected_language="es",
        sender_org="Policía Nacional",
        category="00_Documentos_Importantes",
        urgency="low",
        title_es="TIE / NIE Veruska",
        summary_es="Tarjeta de identidad de extranjero.",
        expiry_date="2027-06-15",
    )
    assert res.category == "00_Documentos_Importantes"
    assert res.expiry_date == "2027-06-15"

    bad = TriageResult(
        classification="info_archive_only",
        title_es="Doc",
        summary_es="Ok",
        expiry_date="invalid",
    )
    assert bad.expiry_date is None

    s = Settings(
        telegram_bot_token="t",
        veruska_telegram_id=1,
        karim_telegram_id=2,
        gemini_api_key="k",
    )
    assert s.enable_voice_replies is True
    assert s.enable_morning_brief is True


def test_barcelona_guide_matches_catalan_and_spanish_bodies():
    g_cap = lookup_barcelona_guide("CatSalut", "Cita en el CAP Raval a través de La Meva Salut")
    assert g_cap is not None
    assert "lamevasalut.gencat.cat" in g_cap.official_url
    assert any("TSI" in p or "sanitaria" in p.lower() for p in g_cap.checklist)

    g_bcn = lookup_barcelona_guide("Ajuntament de Barcelona", "Certificat d'empadronament")
    assert g_bcn is not None
    assert "seu.barcelona.cat" in g_bcn.official_url

    g_ext = lookup_barcelona_guide("Extranjería", "Cita previa renovación TIE / NIE")
    assert g_ext is not None
    assert "icp.administracionelectronica.gob.es" in g_ext.official_url

    assert lookup_barcelona_guide("Zara", "Tu pedido ha salido") is None
