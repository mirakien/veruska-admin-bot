from pathlib import Path

import httpx

from veruska_bot.db import Database
from veruska_bot.ha_bridge import HomeAssistantBridge


async def test_add_and_complete_todo_and_bidirectional_sync(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.connect()
    try:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path)
            if request.url.path.endswith("/services/todo/get_items"):
                return httpx.Response(
                    200,
                    json={
                        "service_response": {
                            "todo.cosas_que_hacer_urgente": {
                                "items": [
                                    {"uid": "uid-ibi-1", "summary": "Pagar IBI", "status": "completed"},
                                    {"uid": "uid-new-2", "summary": "Pagar luz", "status": "needs_action"},
                                ]
                            }
                        }
                    },
                )
            return httpx.Response(200, json={})

        tid = await db.create_task(
            None,
            "Pagar IBI",
            "Detalle",
            "03_Ayuntamiento_y_Generalitat",
            "high",
            120.0,
            "EUR",
            "2027-01-10",
            ha_todo_uid="uid-ibi-1",
        )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            ha = HomeAssistantBridge("http://supervisor/core/api", "tok", http_client=client)
            added_uid = await ha.add_urgent_todo("Pagar luz", due_date="2027-01-20")
            assert added_uid == "uid-new-2"
            assert await ha.complete_todo("uid-new-2") is True

            completed_ids = await ha.sync_completions_from_ha(db)
            assert completed_ids == [tid]
            task = await db.get_task(tid)
            assert task["status"] == "done"
    finally:
        await db.close()


async def test_alexa_alert_disabled_by_default_and_enabled_when_configured():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path})
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ha_off = HomeAssistantBridge("http://supervisor/core/api", "tok", enable_alexa=False, http_client=client)
        assert await ha_off.send_alexa_alert("Aviso urgente") is False
        assert seen == []

        ha_on = HomeAssistantBridge(
            "http://supervisor/core/api",
            "tok",
            alexa_notify_service="notify.alexa_media_2o_echo_pop_de_aythana",
            enable_alexa=True,
            http_client=client,
        )
        assert await ha_on.send_alexa_alert("Aviso urgente") is True
        assert seen[0]["path"].endswith("/services/notify/alexa_media_2o_echo_pop_de_aythana")
