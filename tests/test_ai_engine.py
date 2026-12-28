from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from veruska_bot.ai_engine import AIAnalysisError, AIEngine
from veruska_bot.models import EmailMessage


def _mock_client(return_text: str):
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text=return_text))
    return client


async def test_analyze_catalan_email_returns_structured_triage():
    payload = (
        '{"classification":"action_needed","detected_language":"ca","sender_org":"Agència Tributària de Catalunya",'
        '"category":"02_Hacienda_e_Impuestos","urgency":"high","title_es":"Pago impuesto catalán",'
        '"summary_es":"Te piden pagar un impuesto autonómico antes del día 15.","action_es":"Pagar con la carta de pago",'
        '"amount":142.5,"currency":"EUR","due_date":"2027-01-15","keywords":["hacienda","impuesto","atc"]}'
    )
    engine = AIEngine(api_key="test", client=_mock_client(payload))
    msg = EmailMessage(
        message_id="m1",
        thread_id="t1",
        source_box="inbox",
        sender="atc@gencat.cat",
        subject="Avís de pagament",
        body_text="Cal abonar 142,50 EUR",
    )
    res = await engine.analyze_email(msg)
    assert res.classification == "action_needed"
    assert res.detected_language == "ca"
    assert res.due_date == "2027-01-15"
    assert res.amount == 142.5


async def test_malformed_gemini_json_raises_typed_ai_analysis_error():
    engine = AIEngine(api_key="test", client=_mock_client("{broken json"))
    with pytest.raises(AIAnalysisError):
        await engine.analyze_paper_document(b"\xff\xd8\xff", "image/jpeg")


async def test_compose_formal_reply_accepts_ogg_voice_note():
    payload = (
        '{"target_language":"ca","subject":"Sol·licitud d\'ajornament",'
        '"body_formal":"Benvolguts, sol·licito un ajornament fins divendres.",'
        '"summary_es":"Les pides amablemente pagar el viernes."}'
    )
    client = _mock_client(payload)
    engine = AIEngine(api_key="test", client=client)
    res = await engine.compose_formal_reply("", "Avís de pagament", "ca", voice_bytes=b"OggS-fake")
    assert res.target_language == "ca"
    assert "viernes" in res.summary_es
    assert client.aio.models.generate_content.await_count == 1


async def test_understand_chat_or_voice_and_karim_translation():
    chat_payload = '{"intent":"search_document","search_query":"seguro adeslas","reply_es":"Busco tu póliza de Adeslas ahora mismo."}'
    engine = AIEngine(api_key="test", client=_mock_client(chat_payload))
    intent = await engine.understand_chat_or_voice("Búscame el seguro de Adeslas", None, [], "Sin tareas")
    assert intent.intent == "search_document"
    assert intent.search_query == "seguro adeslas"

    engine_fr = AIEngine(api_key="test", client=_mock_client("Facture impayée de 120 € avant le 15 janvier."))
    fr = await engine_fr.translate_alert_for_karim("Factura luz", "Pagar luz", "Hacer transferencia", "2027-01-15", 120.0, "EUR")
    assert "120" in fr


async def test_503_unavailable_automatically_falls_back_to_secondary_model():
    payload = (
        '{"classification":"info_archive_only","detected_language":"es","sender_org":"Agbar",'
        '"category":"05_Vivienda_y_Suministros","urgency":"low","title_es":"Recibo",'
        '"summary_es":"Pagado."}'
    )
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(
        side_effect=[
            RuntimeError("503 UNAVAILABLE: high demand"),
            SimpleNamespace(text=payload),
        ]
    )
    engine = AIEngine(api_key="test", model="gemini-helium", client=client)
    msg = EmailMessage(message_id="m503", thread_id="t1", source_box="inbox", sender="a@agbar.es", subject="Recibo", body_text="Ok")
    res = await engine.analyze_email(msg)
    assert res.sender_org == "Agbar"
    assert client.aio.models.generate_content.await_count == 2
    assert client.aio.models.generate_content.call_args_list[0].kwargs["model"] == "gemini-helium"
    assert client.aio.models.generate_content.call_args_list[1].kwargs["model"] == "gemini-3.5-flash-lite"
