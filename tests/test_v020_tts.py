import base64
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from veruska_bot.ai_engine import AIAnalysisError, AIEngine


async def test_synthesize_speech_es_returns_wav_bytes():
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    tts_client = MagicMock()
    tts_client.interactions.create.return_value = SimpleNamespace(
        output_audio=SimpleNamespace(data=base64.b64encode(fake_wav).decode("ascii"))
    )
    engine = AIEngine(api_key="test", client=MagicMock(), tts_client=tts_client)
    audio = await engine.synthesize_speech_es("Hola Veruska, tienes una factura pendiente.")
    assert audio == fake_wav
    kwargs = tts_client.interactions.create.call_args.kwargs
    assert kwargs["model"] == "gemini-3.8-flash-lite-tts"
    assert kwargs["response_format"] == {"type": "audio"}


async def test_synthesize_speech_es_raises_ai_analysis_error_when_empty():
    tts_client = MagicMock()
    tts_client.interactions.create.return_value = SimpleNamespace(output_audio=None)
    engine = AIEngine(api_key="test", client=MagicMock(), tts_client=tts_client)
    with pytest.raises(AIAnalysisError):
        await engine.synthesize_speech_es("Hola")
